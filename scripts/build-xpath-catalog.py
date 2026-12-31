"""Generate the designer fallback and the function help from MINA's executable functions."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from app.function_trial import describe, explain
from app.mapper import execute
from app.mapper_xml import parse_xml, xpath_function_palette, xpath_value
from builtin_help_details import BUILTINS, PARAMETERS, PARAMETERS_FOR
from xpath_help_details import (INPUTS, INPUTS_FOR, PROPERTIES, XPATH1_ONLY, details_for, signature_types, type_words)
from xpath_help_examples import (ARGUMENTS, CONSTRUCTORS, CONTEXT_EXPRESSIONS, CONTEXT_ITEM_FUNCTIONS,
                                DATE, DATETIME, DESCRIPTIONS, DURATION, OVERLOADS, TIME,
                                VARIABLE_RESULTS, XML)


def example_for(entry, version, root):
    name, arity = entry['name'], len(entry['args'])
    if name.startswith('xs:'):
        args = [f"'{CONSTRUCTORS[name[3:]]}'"]
    elif '-from-' in name and name.split('-from-')[1] in ('date', 'dateTime', 'time', 'duration'):
        args = [dict(date=DATE, dateTime=DATETIME, time=TIME, duration=DURATION)[name.split('-from-')[1]]]
    else:
        args = list(OVERLOADS.get((name, arity), ARGUMENTS.get(name, ())[:arity]))
    if len(args) != arity:
        raise ValueError(f'XPath {version} {name}#{arity} needs sample inputs')
    call = f'{name}({", ".join(args)})'
    expression = CONTEXT_EXPRESSIONS.get(name, call)
    context_item = not arity and name in CONTEXT_ITEM_FUNCTIONS
    source = '<p:item xmlns:p="urn:mina:example" xml:base="https://example.org/orders/">  12  </p:item>' if context_item else XML
    properties = {'region': 'us-east'} if name == 'project:getMinaProperty' else {}
    note = ''
    try:
        result = xpath_value(parse_xml(source) if context_item else root, expression, version, {}, properties=properties)
    except ValueError as error:
        if name != 'resolve-uri' or arity != 1 or '[err:FONS0005]' not in str(error):
            raise ValueError(f'XPath {version} {expression}: {error}') from error
        note = 'Standalone mappings have no static base URI. Use the two-argument form to supply one explicitly.'
        result = None
    example = {'args': args, 'expression': expression, 'result': json.dumps(result, ensure_ascii=False, allow_nan=False)}
    if note:
        example.update(result='FONS0005 · No static base URI', note=note, error=True)
    if '/' in expression and (re.search(r'(?<![\w:/])/(?:orders|[,)])', expression) or name == 'document-uri') \
            or context_item or name == 'lang':
        example['xml'] = source
    if name in ('xs:QName', 'id', 'element-with-id', 'idref'):
        example['xml'] = XML
    if properties:
        example['properties'] = properties
    if name in VARIABLE_RESULTS:
        sample, pattern, note = VARIABLE_RESULTS[name]
        if not re.fullmatch(pattern, str(result)):
            raise ValueError(f'Unexpected variable result for {name}: {result!r}')
        example.update(result=json.dumps(sample), note=note, variable=True)
    if name == 'static-base-uri':
        example['note'] = 'A standalone expression has no configured static base URI, so this example returns an empty sequence.'
    if name == 'document-uri':
        example['note'] = 'Inline XML has no document URI, so this example returns an empty sequence.'
    if name == 'idref':
        example['note'] = 'The sample document has no typed ID references, so the result is an empty sequence.'
    if name == 'unordered':
        example['note'] = 'This evaluation retained the input order. Do not rely on a particular order.'
    if name in {'default-collation', 'in-scope-prefixes'}:
        example['note'] = 'This value reflects the sample evaluation context.'
    return example

def help_cases(entry, version, cases):
    """The cases for this number of inputs. A form with one more optional input repeats the shorter form's."""
    arity = len(entry['args'])
    fitting = [case for case in cases if len(case) == arity + 1 and not (arity and case[1].startswith('='))
               or len(case) == 2 and case[1].startswith('=')]
    if not fitting and arity:
        sample = entry['example']['args'][-1]
        fitting = [(*case, sample) for case in cases if len(case) == arity]
    if entry['args'][-1:] == ['...'] or entry['name'] == 'concat':
        fitting = [case for case in cases if len(case) > arity]
    if version == '1.0':  # XPath 1.0 has no lists in brackets and no typed values.
        fitting = [case for case in fitting if not any(arg.startswith('(') or 'xs:' in arg for arg in case[1:])]
    return fitting


def xpath_help(entry, version, root):
    name = entry['name']
    returns, cases = XPATH1_ONLY.get(name) if version == '1.0' and name in XPATH1_ONLY else details_for(name)
    types, result = signature_types(entry['signature'])
    if len(types) != len(entry['args']): raise ValueError(f'{name}: the signature and the input labels do not match')
    shown = []
    for note, *args in help_cases(entry, version, cases):
        written = args[0][1:] if args and args[0].startswith('=') else ''
        expression = written or f'{name}({", ".join(args)})'
        item = {'args': [] if written else args, 'expression': expression, 'note': note}
        try:
            outcome = describe(xpath_value(root, expression, version, {}, properties=PROPERTIES), indent=None)
            item.update(result=outcome['result'], kind=outcome['kind'])
        except ValueError as error:
            item.update(result=explain(error), kind='error')
        shown.append(item)
    return {'returns': returns, 'output': type_words(result), 'cases': shown,
            'inputs': [{'type': type_words(kind), 'about': INPUTS_FOR.get((name, label)) or INPUTS[label]}
                       for label, kind in zip(entry['args'], types)]}


def builtin_parameters(signature):
    return [label.strip() for label in signature[signature.index('(') + 1:signature.rindex(')')].split(',') if label.strip()]


def builtin_help(name, signature, sample):
    returns, cases = BUILTINS[name]
    shown = []
    for note, *args in cases:
        source = f'{name}({", ".join("${input[" + str(index + 1) + "]}" for index in range(len(args)))})'
        options = {'nullPolicy': 'keep', 'lookupTables': sample.get('lookupTables') or {}}
        item = {'args': args, 'note': note}
        try: item['result'] = execute({'input': args}, [{'target': 'result', 'source': source}], options)['result']
        except (ValueError, ArithmeticError) as error: item['error'] = str(error).removeprefix('result: ')
        shown.append(item)
    parameters = []
    for label in builtin_parameters(signature):
        bare = label.removesuffix('?')
        parameters.append({'name': bare, 'optional': label.endswith('?'), 'about': PARAMETERS_FOR.get((name, bare)) or PARAMETERS[bare]})
    return {'returns': returns, 'parameters': parameters, 'cases': shown}


def builtin_signatures():
    source = (ROOT / 'frontend/src/mapper-functions.ts').read_text(encoding='utf-8')
    found = dict(re.findall(r'^  fn\("[^"]+", "([^"]+)", "([^"]+)"', source, re.M))
    for names, form in re.findall(r'^  \.\.\.\[([^\]]+)\]\.map\(\(name\) => fn\("[^"]+", name, `\$\{name\}(\([^)]*\))`', source, re.M):
        found.update({name: name + form for name in re.findall(r'"([^"]+)"', names)})
    return found


def generate_help(catalog):
    samples = json.loads((ROOT / 'frontend/src/mapper-function-examples.json').read_text(encoding='utf-8'))
    signatures = builtin_signatures()
    if set(signatures) != set(BUILTINS) or set(samples) != set(BUILTINS):
        raise ValueError('Mapping functions without help: ' + ', '.join(sorted((set(signatures) | set(samples)) ^ set(BUILTINS))))
    root = parse_xml(XML)
    help_text = {'properties': PROPERTIES, 'xml': XML,
                 'xpath': {version: {f"{entry['name']}#{len(entry['args'])}": xpath_help(entry, version, root) for entry in entries}
                           for version, entries in catalog.items()},
                 'builtin': {name: builtin_help(name, signatures[name], samples[name]) for name in samples}}
    return json.dumps(help_text, ensure_ascii=False, indent=1, allow_nan=False) + '\n'


def generate():
    catalog={version:xpath_function_palette(version) for version in ('1.0','2.0')}
    root = parse_xml(XML)
    for version, entries in catalog.items():
        catalog[version] = [
            {**entry, 'description': DESCRIPTIONS.get(entry['name'], entry['description']),
             'example': example_for(entry, version, root)}
            for entry in entries
        ]
    return catalog, ('// Generated by scripts/build-xpath-catalog.py; do not hand-edit the inventory.\n'
        'export type XPathExample = {args:string[];expression:string;result:string;xml?:string;properties?:Record<string,string>;note?:string;error?:boolean;variable?:boolean};\n'
        'export type XPathFunction = {name:string;args:string[];category:string;signature:string;description:string;example?:XPathExample};\n'
        'export const xpathCatalog: Record<string,(XPathFunction & {example:XPathExample})[]> = '+json.dumps(catalog,indent=2)+';\n')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true');args=parser.parse_args()
    catalog,text=generate()
    outputs={ROOT/'frontend/src/xpath-catalog.ts':text, ROOT/'frontend/src/function-help.json':generate_help(catalog)}
    if args.check:
        for output,text in outputs.items():
            if not output.is_file() or output.read_text(encoding='utf-8').replace('\r\n','\n')!=text:raise SystemExit(f'{output.name} is stale; run scripts/build-xpath-catalog.py in the backend environment')
        print('Designer XPath inventory and function help match the runtime.')
    else:
        for output,text in outputs.items():output.write_text(text,encoding='utf-8')
        print('Generated full designer XPath inventory and function help.')
