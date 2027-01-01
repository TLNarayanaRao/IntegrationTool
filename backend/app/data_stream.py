"""Nested tabular records, bounded logical-row recovery and atomic file streams."""
from .json_exact import dumps_exact, exact_float
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
import csv
import codecs
import io
import json
import math
import os
from pathlib import Path
import tempfile

from .input_report import LIMIT, InputErrors, json_reader, report
from .mapping_documents import pointer_parts, select, MissingPointer

# Set once under Python's import lock. Individual readers enforce their own
# smaller logical-record budget before invoking the shared C CSV parser.
csv.field_size_limit(max(csv.field_size_limit(), 64 * 1024**2))


def integer(value, default, maximum):
    if value in (None, ''): return default
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer(): raise ValueError('Stream limits must be integers')
    result = int(value)
    if not 1 <= result <= maximum: raise ValueError('Stream limit is outside its supported range')
    return result


def json_value(text):
    def bad(value): raise ValueError('Non-finite JSON value')
    def number(value):
        parsed = float(value)
        return exact_float(value, parsed) if math.isfinite(parsed) else bad(value)
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('Duplicate JSON field')
            result[key] = value
        return result
    value=json.loads(text, parse_constant=bad, parse_float=number, object_pairs_hook=pairs)
    pending=[(value,0)]; visited=0
    while pending:
        item,depth=pending.pop();visited+=1
        if depth>64 or visited>1000000: raise ValueError('JSON record exceeds nesting/complexity limit')
        if isinstance(item,dict): pending.extend((child,depth+1) for child in item.values())
        elif isinstance(item,list): pending.extend((child,depth+1) for child in item)
    return value


def paths_for(names, mapping=None):
    if len(names)>10000: raise ValueError('Data layout exceeds 10000 columns')
    if isinstance(mapping, str): mapping = json_value(mapping)
    if mapping is None: mapping = {}
    if not isinstance(mapping, dict) or any(key not in names for key in mapping):
        raise ValueError('Field paths must map declared column names to JSON Pointers')
    paths = {name: pointer_parts(mapping.get(name, '/' + '/'.join(part.replace('~','~0').replace('/','~1') for part in name.split('.')))) for name in names}
    tree = {}
    for parts in paths.values():
        if not parts or len(parts) > 64: raise ValueError('Nested field paths require one to 64 segments')
        current=tree
        for part in parts:
            if None in current: raise ValueError('Nested field paths overlap or duplicate another column')
            current=current.setdefault(part,{})
        if current: raise ValueError('Nested field paths overlap or duplicate another column')
        current[None]=True
    return paths


def schema_columns(shape, record_name='', unwrap=True):
    properties = shape.get('properties',{})
    repeated = [(name,field) for name,field in properties.items() if field.get('type')=='array']
    if record_name:
        chosen = next((field for name,field in repeated if name==record_name),None)
        if chosen is None: raise ValueError('recordElement must select a repeating schema child')
        shape = chosen.get('items',{})
    elif unwrap and len(repeated)==1 and len([name for name in properties if not name.startswith('@')])==1:
        shape = repeated[0][1].get('items',{})
    if shape.get('type')=='array': shape=shape.get('items',{})
    names=[];types=[];paths={}
    def walk(node,parts):
        if node.get('properties') and node.get('type')!='array':
            for name,child in node['properties'].items(): walk(child,parts+[name])
        elif parts:
            name='.'.join(parts)
            if name in paths: raise ValueError('Schema column names conflict; supply explicit fields and fieldPaths')
            names.append(name);types.append('json' if node.get('type') in ('array','object') else node.get('type','string'))
            paths[name]='/'+'/'.join(part.replace('~','~0').replace('/','~1') for part in parts)
    walk(shape,[])
    return names,types,paths


def nest_record(record, paths):
    result = {}; slots=0
    for name, parts in paths.items():
        current = result
        for i, part in enumerate(parts):
            last = i == len(parts)-1
            if isinstance(current, list):
                if not part.isdigit() or str(int(part)) != part or int(part) > 1000: raise ValueError('Nested array index must be 0 to 1000')
                index = int(part)
                slots+=max(0,index+1-len(current))
                if slots>10000: raise ValueError('Nested array allocation exceeds 10000 slots')
                while len(current) <= index: current.append(None)
                if last: current[index] = record[name]; break
                if current[index] is None: current[index] = [] if parts[i+1].isdigit() else {}
                current = current[index]
            else:
                if not isinstance(current, dict): raise ValueError('Conflicting nested field containers')
                if last: current[part] = record[name]; break
                current = current.setdefault(part, [] if parts[i+1].isdigit() else {})
    return result


def flatten_record(record, paths, strict=False):
    result = {}; problems = []
    for name, parts in paths.items():
        try: result[name] = select(record, parts)
        except MissingPointer:
            if strict: problems.append('Missing nested field: ' + name)
            result[name] = None
    if strict:
        tree={}
        for parts in paths.values():
            current=tree
            for part in parts: current=current.setdefault(part,{})
            current[None]=True
        def check(value, branch, path=''):
            if None in branch: return
            for key, child in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
                here = f'{path}.{key}' if path else str(key)
                if isinstance(value, list): key = str(key)
                if key not in branch: problems.append('Undeclared nested field: ' + here)
                else: check(child,branch[key],here)
        check(record, tree)
    if problems: raise ValueError('; '.join(problems))
    return result


@dataclass
class Row:
    values: object
    raw: str
    error: str
    position: object
    line: int = 0  # 1-based physical line where the record starts; 0 when unknown


def _friendly_csv_error(message):
    lowered = message.lower()
    if 'unexpected end of data' in lowered or 'unterminated' in lowered:
        return 'Unterminated quoted field (a quote opened in this record is never closed)'
    if "expected after '\"'" in lowered:
        return 'Unexpected text after a closing quote; quote the whole field and double embedded quotes'
    return message


def logical_rows(handle, delimiter, any_character, fixed, maximum, max_lines, recovery, continuing, parser, first_line=0, positions=True):
    """Read bounded physical lines, retaining seek cookies for replay/batching.

    ``first_line`` is the 1-based physical line number of the next line read
    (0 when unknown, for example after resuming at a byte offset).
    ``positions=False`` skips the seek cookies (``Row.position`` is None):
    ``TextIOWrapper.tell()`` per line made whole-file reads ~40% slower."""
    tell = handle.tell if positions else (lambda: None)
    pending = deque()
    counter = [first_line - 1 if first_line else -1]
    def line():
        if pending: return pending.popleft()
        text = handle.readline(maximum+1)
        if not text: return None
        number = 0
        if counter[0] >= 0:
            counter[0] += 1; number = counter[0]
        # A character is at most 4 UTF-8 bytes; only encode lines that could exceed.
        if 4*len(text) > maximum and len(text.encode('utf-8')) > maximum:
            while text and not text.endswith(('\n','\r')):
                more = handle.readline(maximum+1)
                if not more or more.endswith(('\n','\r')): break
            return (text.encode('utf-8')[:maximum].decode('utf-8',errors='ignore'), tell(), True, number)
        return text, tell(), False, number
    single = len(delimiter) == 1
    while True:
        first = line()
        if first is None: return
        buffer = [first]; size = None; message = ''
        while True:
            raw = first[0] if len(buffer) == 1 else ''.join(item[0] for item in buffer)
            if first[2]: message = 'Data record exceeds byte limit'; break
            if fixed:
                yield Row(raw.rstrip('\r\n'), raw.rstrip('\r\n'), '', first[1], first[3]); break
            try:
                values = list(csv.reader(io.StringIO(raw, newline=''), delimiter=delimiter, strict=True)) if single else list(parser(raw,delimiter,any_character))
                if len(values) != 1: raise ValueError('Unexpected record boundary')
                message = ''
                yield Row(values[0],raw.rstrip('\r\n'),'',buffer[-1][1],first[3]); break
            except (csv.Error, ValueError) as error:
                message = _friendly_csv_error(str(error))
                incomplete = message.startswith('Unterminated')
                if not incomplete or recovery == 'physical-line' or len(buffer) >= max_lines: break
                following = line()
                if following is None: break
                if size is None: size = len(first[0].encode('utf-8'))
                buffer.append(following); size += len(following[0].encode('utf-8'))
                if size > maximum or following[2]: message = 'Data record exceeds byte limit'; break
        if message:
            if not continuing: raise ValueError(f'Line {first[3]}: {message}' if first[3] else message)
            # The first physical line is rejected; re-evaluate following lines
            # rather than swallowing good rows after an unterminated quote.
            for item in reversed(buffer[1:]): pending.appendleft(item)
            yield Row(None, first[0].rstrip('\r\n'), message, first[1], first[3])


def json_line_errors(number, text, error):
    """Everything wrong in line ``number`` of a JSON Lines file."""
    reader = json_reader(text, duplicates='error', number=exact_float)
    return [f'Line {number}' + item.removeprefix('Line 1') for item in reader.errors] if reader and reader.errors else [f'Line {number}: {error}']


class StreamErrors:
    """The errors of a file stream that stops on errors. It still reads the whole file to report all of them."""

    def __init__(self, cfg, ctx):
        self.texts, self.ctx = [], ctx
        self.fault_type = 'ParseDataException' if cfg.get('operation') == 'parse' else 'RenderDataException'

    def __bool__(self):
        return bool(self.texts)

    def add(self, where, error):
        """Keep the error, or raise it again when it ends the stream."""
        if callable(self.ctx.get('_formatCancelled')) and self.ctx['_formatCancelled'](): raise error
        texts = error.errors if isinstance(error, InputErrors) else [str(error)]
        if len(texts) == 1 and 'maximum' in texts[0] and texts[0] in self.texts: return  # once, not for every later record
        self.extend(f'{where}: {text}' if where and not text.startswith(('Record ', 'Line ', 'Whole-file maximum')) else text for text in texts)

    def extend(self, texts):
        self.texts.extend(texts)
        if len(self.texts) >= LIMIT: self.refuse()

    def refuse(self):
        if self.texts: raise report('', self.texts, fault_type=self.fault_type, cause='ValueError')


class AtomicText:
    def __init__(self, path, encoding):
        codecs.lookup(encoding)
        self.path = Path(path).expanduser().resolve()
        fd, name = tempfile.mkstemp(prefix='.'+self.path.name+'.',suffix='.mina-part',dir=self.path.parent)
        self.temp = Path(name); self.handle = os.fdopen(fd,'w',encoding=encoding,newline='')
    def __enter__(self): return self
    def commit(self):
        self.handle.flush(); os.fsync(self.handle.fileno()); self.handle.close()
        os.replace(self.temp,self.path)
    def __exit__(self,*args):
        self.handle.close()
        self.temp.unlink(missing_ok=True)


def execute_stream(formats, cfg, ctx):
    from .data_groups import FileValidator, execute_grouped
    if any(formats.as_bool(cfg.get(key)) for key in ('groupRecords','wholeFileValidation','wholeFileXsd')) and str(cfg.get('blankLinePolicy','Skip')).lower()=='stop':
        raise ValueError('Whole-file processing cannot stop at a blank line; choose Skip or Keep')
    if formats.as_bool(cfg.get('groupRecords')):return execute_grouped(formats,cfg,ctx)
    parsing = cfg.get('operation') == 'parse'
    source = cfg.get('fileName') or cfg.get('filePath') if parsing else cfg.get('streamInputFile')
    target = cfg.get('streamOutputFile'); reject = cfg.get('streamErrorFile')
    if not source or not target: raise ValueError('Streaming Data requires an input file and streamOutputFile')
    source, target = Path(str(source)).expanduser().resolve(), Path(str(target)).expanduser().resolve()
    paths = [source,target]+([Path(str(reject)).expanduser().resolve()] if reject else [])
    for i, path in enumerate(paths):
        for other in paths[:i]:
            if path == other or path.exists() and other.exists() and os.path.samefile(path,other):
                raise ValueError('Streaming input, output and error files must be different')
    batch_size = integer(cfg.get('streamBatchSize'),500,10000)
    maximum = integer(cfg.get('streamMaxRecordBytes'),1048576,64*1024**2)
    if maximum < 256: raise ValueError('Streaming record limit must be at least 256 bytes')
    batch_bytes = integer(cfg.get('streamMaxBatchBytes'),8*1024**2,64*1024**2)
    if maximum > batch_bytes: raise ValueError('Record byte limit must not exceed batch byte limit')
    initial = source.stat(); identity = (initial.st_size,initial.st_mtime_ns)
    def unchanged():
        if callable(ctx.get('_formatCancelled')) and ctx['_formatCancelled'](): raise ValueError('Data streaming cancelled')
        info = source.stat()
        if (info.st_size,info.st_mtime_ns) != identity: raise ValueError('Streaming input file changed during processing')
    count = errors = batches = 0; wrote = False
    found = StreamErrors(cfg,ctx)
    with ExitStack() as stack:
        output = stack.enter_context(AtomicText(target,'utf-8' if parsing else str(cfg.get('fileEncoding') or 'utf-8')))
        rejects = stack.enter_context(AtomicText(paths[2],'utf-8')) if reject else None
        validator=stack.enter_context(FileValidator(formats,cfg,ctx,target))
        def write_record(value, destination):
            text = dumps_exact(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))
            if len(text.encode('utf-8')) > maximum: raise ValueError('Stream output record exceeds byte limit')
            destination.handle.write(text+'\n')
        if parsing:
            local = {**ctx,'formatCursors':{},'context':{**ctx.get('context',{}),'activityId':'data-stream'}}
            options = {**cfg,'streaming':False,'inputSource':'File path','fileName':str(source),'manualStartRecord':False,
                       'noOfRecords':batch_size,'streamMaxRecordBytes':maximum,'_maxBatchBytes':batch_bytes,'_streamRecordsOnly':True,'_inStream':True}
            if validator.xsd:
                options['validateOutput']=False
                options['_recordShape']=validator.shape['properties'][validator.record_name]['items']
            options.pop('startRecord',None)
            stops = not formats.as_bool(cfg.get('continueOnError'))
            if stops: options.update(continueOnError=True,_collectErrors=True)
            while True:
                unchanged(); result = formats.flat_data(options,local); batches += 1
                for number, record in zip(result.get('_numbers') or range(count+1,count+1+len(result['records'])), result['records']):
                    try:
                        validator.physical(record);validator.logical(record)
                        if not found: write_record(record,output)
                    except ValueError as error:
                        if not stops: raise
                        found.add(f'Record {number}',error)
                    count += 1
                for error in result['ErrorRows']['error']:
                    if stops: found.extend(error['_located']);continue
                    errors += 1
                    if rejects:
                        safe = dict(error)
                        raw = safe.get('raw','').encode('utf-8'); message = safe.get('message','').encode('utf-8')
                        safe['raw'] = raw[:maximum//4].decode('utf-8',errors='ignore')
                        safe['message'] = message[:maximum//4].decode('utf-8',errors='ignore')
                        safe['rawTruncated'] = len(raw)>maximum//4
                        write_record(safe,rejects)
                if result['done']: break
        else:
            fixed = str(cfg.get('format','delimited')).lower() in ('fixed','fixed width')
            ending = {'auto':'\n','lf':'\n','cr':'\r','crlf':'\r\n'}.get(str(cfg.get('lineSeparator',cfg.get('lineEnding','Auto'))).lower(),cfg.get('lineEnding','\n'))
            final = formats.as_bool(cfg.get('includeFinalLineSeparator'),not fixed and len(str(cfg.get('delimiter',',')))==1)
            batch = []; size = 0; skipped = 0; numbers = []
            def flush():
                nonlocal count,batches,wrote,batch,size,numbers
                unchanged()
                for number,record in zip(numbers,batch):
                    try:validator.physical(record);validator.logical(record)
                    except ValueError as error:found.add(f'Record {number}',error)
                options={**cfg,'streaming':False,'records':batch,'header':formats.as_bool(cfg.get('header'),True) and batches==0,
                         'includeFinalLineSeparator':False,'_inStream':True,'_recordNumbers':numbers}
                if validator.xsd:
                    options['validateInput']=False
                    options['_recordShape']=validator.shape['properties'][validator.record_name]['items']
                try: result = formats.flat_data(options, {**ctx,'last':batch})
                except InputErrors as error:
                    found.add('',error); result = {'text':''}
                text = '' if found else result['text']
                if len(text.encode('utf-8')) > 8*batch_bytes: raise ValueError('Rendered stream batch exceeds expansion limit')
                if wrote and text: output.handle.write(ending)
                output.handle.write(text); wrote = wrote or bool(text)
                count += len(batch); batches += 1; batch=[];size=0;numbers=[]
            with source.open(encoding='utf-8-sig',newline='') as handle:
                line_number = 0
                while True:
                    if callable(ctx.get('_formatCancelled')) and ctx['_formatCancelled'](): raise ValueError('Data streaming cancelled')
                    line = handle.readline(maximum+1)
                    if not line: break
                    line_number += 1
                    length = len(line.encode('utf-8'))
                    if length > maximum: raise ValueError('JSON Lines input record exceeds byte limit')
                    if not line.strip(): continue
                    try:
                        try: value = json_value(line)
                        except ValueError as error:
                            found.extend(json_line_errors(line_number,line,error)); skipped += 1; continue
                        if not isinstance(value,dict): raise ValueError('Render Data stream requires JSON Lines record objects')
                    except ValueError as error:
                        found.add(f'Line {line_number}',error); skipped += 1; continue
                    if batch and (len(batch)>=batch_size or size+length>batch_bytes): flush()
                    batch.append(value);size+=length;numbers.append(count+len(batch)+skipped)
                if batch or not batches: flush()
            if wrote and final: output.handle.write(ending)
        unchanged()
        found.refuse()
        validation=validator.finish(errors)
        unchanged()
        if rejects: rejects.commit()
        output.commit()
    return {'streamed':True,'filePath':str(target),'recordCount':count,'errorCount':errors,'batchCount':batches,
            'errorFile':str(paths[2]) if reject else None,'done':True,
            **({'validation':validation} if validator.enabled or validator.xsd else {})}
