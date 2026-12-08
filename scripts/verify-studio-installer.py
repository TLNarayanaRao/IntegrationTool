"""Extract and verify NSIS payloads without installing over the user's Studio."""
from __future__ import annotations
import argparse,json,os,subprocess,sys,tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def run(*arguments,**options):
    result=subprocess.run(list(map(str,arguments)),capture_output=True,text=True,**options)
    if result.returncode:raise RuntimeError(result.stdout[-5000:]+result.stderr[-5000:])
    return result.stdout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('installer')
    parser.add_argument('--expect-key-gate', action='store_true')
    args=parser.parse_args()
    installer=Path(args.installer).resolve()
    # The full 7-Zip binary can read the outer NSIS archive as well as its 7z payload.
    seven = run(
        'node', '-p', "require('7zip-bin-full').path7z",
        cwd=ROOT/'frontend', timeout=30, encoding='utf-8',
    ).strip()
    # Keep extraction paths independent of the checkout depth on Windows.
    with tempfile.TemporaryDirectory(prefix='mina-install-') as folder:
        folder=Path(folder)
        run(seven,'x','-tNsis',installer,'-o'+str(folder/'outer'),'-y',timeout=180)
        if args.expect_key_gate:
            verifier = ROOT/'frontend/build/installer-key-hash.ps1'
            embedded = list((folder/'outer').rglob(verifier.name))
            if len(embedded) != 1 or embedded[0].read_bytes() != verifier.read_bytes():
                raise ValueError('The protected installer is missing its expected key validator')
        packages=list((folder/'outer').rglob('app-64.7z'))
        if len(packages)!=1:raise ValueError('Expected one x64 application payload inside NSIS')
        target=folder/'payload';run(seven,'x',packages[0],'-o'+str(target),'-y',timeout=180)
        manifest=installer.with_name(installer.name.replace('-Setup.exe','-Payload-SBOM.cdx.json'))
        print(run(sys.executable,ROOT/'scripts/artifact-sbom.py',target,'--output',manifest,'--installer',installer,'--verify',timeout=180).strip())
        for name in ('MINARuntime','MINAWorker'):
            runtime=target/'resources/runtime'/name
            print(run(sys.executable,ROOT/'scripts/artifact-sbom.py',runtime,'--output',runtime/'legal/SBOM.artifact.cdx.json','--verify',timeout=180).strip())
            legal=runtime/'legal'
            for file in ('THIRD_PARTY_NOTICES.txt','SBOM.cdx.json','RELEASE_REVIEW.json','REPLACEMENT_LIBRARIES.txt'):
                if not (legal/file).is_file():raise ValueError('Missing packaged legal document: '+str(file))
            for library in ('paramiko','ldap3','psycopg','certifi'):
                if not (legal/'licenses/python'/library).is_dir():raise ValueError('Missing library license: '+library)
            bundled=json.loads((legal/'SBOM.artifact.cdx.json').read_text(encoding='utf-8'))
            for component in bundled['components']:
                if component.get('purl','').startswith('pkg:pypi/') and not (legal/'licenses/python'/component['name']).is_dir():
                    raise ValueError('Bundled Python component has no license directory: '+component['name'])
            if not list((legal/'sources').glob('*')):raise ValueError('Missing corresponding-source archives')
            if not (legal/'java/library-sources.zip').is_file():raise ValueError('Missing Java library source material')
            bridge_root=runtime/'java-bridge'
            classes=bridge_root/'classes'
            bridge=classes/'com/mina/bridge/MinaJavaBridge.class'
            java=bridge_root/'runtime/bin/java.exe'
            if not bridge.is_file() or not java.is_file():raise ValueError('Missing bundled Java bridge/runtime: '+name)
            if ({item.name for item in bridge_root.iterdir()} != {'classes', 'runtime'}
                    or any(not item.is_relative_to(bridge.parent) for item in classes.rglob('*.class'))):
                raise ValueError('Unexpected files in the bundled Java bridge: '+name)
            run(java,'-version',timeout=30)
            replacement=folder/'replacement';(replacement/'paramiko').mkdir(parents=True,exist_ok=True)
            (replacement/'paramiko/__init__.py').write_text('RECIPIENT_REPLACEMENT=True\n')
            resolved=json.loads(run(runtime/(name+'.exe'),'--mina-library-info',env={**os.environ,'MINA_LIBRARY_PATH':str(replacement)},timeout=30))
            if Path(resolved['paramiko']).resolve()!=(replacement/'paramiko/__init__.py').resolve():
                raise ValueError('Frozen runtime did not honor the library replacement directory')
        runtime=target/'resources/runtime/MINARuntime/MINARuntime.exe'
        print(run(sys.executable,ROOT/'scripts/smoke-test-packaged-runtime.py',runtime,timeout=90).strip())
        print('Installer payload: hashes, notices, sources, bundled Java, replacement-library resolution and designer/runtime HTTP checks passed.')


if __name__=='__main__':main()
