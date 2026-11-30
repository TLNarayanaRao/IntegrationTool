"""Python adapter for Java Invoke in Studio and exported workflows."""

import asyncio
import json
import os
import tempfile
from pathlib import Path


async def java_invoke(cfg, payload):
    command = cfg.get('command') or os.getenv('JAVA_WORKER_COMMAND')
    if command:
        proc = await asyncio.create_subprocess_shell(command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await proc.communicate(json.dumps({'className': cfg.get('className'), 'method': cfg.get('method'), 'payload': payload}).encode())
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
                try: await asyncio.wait_for(proc.wait(), timeout=1)
                except asyncio.TimeoutError:
                    proc.kill(); await proc.wait()
            raise
        if proc.returncode: raise RuntimeError(err.decode() or 'Java worker failed')
        return json.loads(out.decode())
    class_name, method = str(cfg.get('className') or '').strip(), str(cfg.get('method') or '').strip()
    if not class_name or not method: raise RuntimeError('Java Invoke requires a class name and method')
    artifact = Path(str(cfg.get('artifactPath') or '')).expanduser()
    source = str(cfg.get('sourceCode') or '')
    parameters = cfg.get('parameters')
    if not isinstance(parameters, list): parameters = [cfg.get('payload', payload)]
    helper = '''import java.lang.reflect.*; public class MinaInvoker { public static void main(String[] a) throws Exception { Class<?> c=Class.forName(a[0]); Method found=null; for(Method m:c.getMethods()) if(m.getName().equals(a[1])&&m.getParameterCount()==a.length-2){found=m;break;} if(found==null) throw new NoSuchMethodException(a[0]+"."+a[1]); Object[] v=new Object[found.getParameterCount()]; Class<?>[] t=found.getParameterTypes(); for(int i=0;i<v.length;i++){String s=a[i+2]; v[i]=t[i]==String.class?s:t[i]==int.class||t[i]==Integer.class?Integer.valueOf(s):t[i]==long.class||t[i]==Long.class?Long.valueOf(s):t[i]==double.class||t[i]==Double.class?Double.valueOf(s):t[i]==boolean.class||t[i]==Boolean.class?Boolean.valueOf(s):s;} Object target=Modifier.isStatic(found.getModifiers())?null:c.getDeclaredConstructor().newInstance(); Object out=found.invoke(target,v); if(out!=null) System.out.print(out); }}'''
    with tempfile.TemporaryDirectory(prefix='mina-java-') as folder:
        root = Path(folder); (root / 'MinaInvoker.java').write_text(helper, encoding='utf-8')
        classpath = str(root)
        compile_inputs = [str(root / 'MinaInvoker.java')]
        if source:
            java_file = root / f'{class_name.rsplit(".", 1)[-1]}.java'; java_file.write_text(source, encoding='utf-8'); compile_inputs.append(str(java_file))
        elif artifact.exists() and artifact.suffix.lower() == '.java': compile_inputs.append(str(artifact)); classpath += os.pathsep + str(artifact.parent)
        elif artifact.exists() and artifact.suffix.lower() == '.jar': classpath += os.pathsep + str(artifact)
        elif artifact.exists() and artifact.suffix.lower() == '.class': classpath += os.pathsep + str(artifact.parent)
        elif not artifact.exists(): raise RuntimeError('Java Invoke requires an existing JAR/class/source artifact or inline source')
        compiler = await asyncio.create_subprocess_exec('javac', '-cp', classpath, '-d', str(root), *compile_inputs, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try: _, compile_error = await compiler.communicate()
        except asyncio.CancelledError:
            if compiler.returncode is None: compiler.kill(); await compiler.wait()
            raise
        if compiler.returncode: raise RuntimeError(f'Java compilation failed: {compile_error.decode().strip()}')
        args = [json.dumps(value, separators=(',', ':')) if isinstance(value, (dict, list)) else str(value) for value in parameters]
        process = await asyncio.create_subprocess_exec('java', '-cp', classpath, 'MinaInvoker', class_name, method, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try: out, err = await asyncio.wait_for(process.communicate(), timeout=float(cfg.get('timeout') or 60))
        except asyncio.CancelledError:
            if process.returncode is None:
                process.terminate()
                try: await asyncio.wait_for(process.wait(), timeout=1)
                except asyncio.TimeoutError:
                    process.kill(); await process.wait()
            raise
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError('Java method invocation timed out')
        if process.returncode: raise RuntimeError(err.decode().strip() or 'Java method invocation failed')
        value = out.decode().strip()
        try: value = json.loads(value)
        except ValueError: pass
        return {'methodReturnValue': value, 'className': class_name, 'method': method}
