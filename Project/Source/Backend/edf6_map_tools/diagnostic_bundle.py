from __future__ import annotations
import hashlib,json,zipfile
from pathlib import Path

SCHEMA='EDF6_MAP_TOOLS_DIAGNOSTIC_BUNDLE_V1'
ZIP_EPOCH=(1980,1,1,0,0,0)

class DiagnosticBundleError(ValueError):pass

def _sha(p:Path)->str:
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def _json_bytes(x)->bytes:return (json.dumps(x,indent=2,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n').encode('utf-8')

def _zip_write(z:zipfile.ZipFile,name:str,data:bytes):
    info=zipfile.ZipInfo(name,ZIP_EPOCH);info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o644<<16;z.writestr(info,data)

def build_diagnostic_bundle(project_path:Path,output_dir:Path,dest:Path|None=None)->dict:
    project_path=Path(project_path).resolve();output_dir=Path(output_dir).resolve()
    if not project_path.is_file():raise DiagnosticBundleError('project.json missing')
    br=output_dir/'BUILD_REPORT.json';ws=output_dir/'EDF6_MAP_TOOLS_WORKSPACE.json';wr=output_dir/'EDF6_MAPPER_WORKFLOW_REPORT.json'
    for p in (br,ws,wr):
        if not p.is_file():raise DiagnosticBundleError(f'required diagnostic file missing: {p.name}')
    report=json.loads(br.read_text(encoding='utf-8'));files=report.get('files') or {}
    resources={}
    for name,meta in sorted(files.items(),key=lambda kv:kv[0].casefold()):
        q=output_dir/name
        if not q.is_file():raise DiagnosticBundleError(f'BUILD_REPORT resource missing: {name}')
        resources[name]={'bytes':q.stat().st_size,'sha256':_sha(q),'reported':meta}
    ledger={'schema':SCHEMA,'status':'PASS_METADATA_ONLY','project':project_path.name,'resource_count':len(resources),'resources':resources,'note':'Runtime resource payload bytes are intentionally omitted; exact size/SHA-256 ledger is included.'}
    entries={'Project/project.json':project_path.read_bytes(),'Build/BUILD_REPORT.json':br.read_bytes(),'Build/EDF6_MAP_TOOLS_WORKSPACE.json':ws.read_bytes(),'Build/EDF6_MAPPER_WORKFLOW_REPORT.json':wr.read_bytes(),'Build/RESOURCE_HASHES.json':_json_bytes(ledger)}
    nav=project_path.parent/'Navigation'/'fresh_navmesh_request.json'
    if nav.is_file():entries['Project/Navigation/fresh_navmesh_request.json']=nav.read_bytes()
    scatter=project_path.parent/'Authoring'/'static_scatter.json'
    if scatter.is_file():entries['Project/Authoring/static_scatter.json']=scatter.read_bytes()
    # Include compact JSON diagnostics only; never sweep arbitrary binary build outputs.
    for q in sorted(output_dir.glob('*.json'),key=lambda p:p.name.casefold()):
        if q.name in {'BUILD_REPORT.json','EDF6_MAP_TOOLS_WORKSPACE.json','EDF6_MAPPER_WORKFLOW_REPORT.json'}:continue
        if q.stat().st_size<=2*1024*1024:entries['Build/Diagnostics/'+q.name]=q.read_bytes()
    dest=Path(dest or (output_dir/'EDF6_MAP_TOOLS_DIAGNOSTIC_BUNDLE.zip')).resolve();dest.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(dest,'w') as z:
        for name,data in sorted(entries.items(),key=lambda kv:kv[0].casefold()):_zip_write(z,name,data)
    return {'schema':SCHEMA,'status':'PASS','path':str(dest),'bytes':dest.stat().st_size,'sha256':_sha(dest),'entries':len(entries),'resource_count':len(resources)}
