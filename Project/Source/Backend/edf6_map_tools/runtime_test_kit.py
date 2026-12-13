from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

try:
    from .map_family_identity import validate_map_family
except ImportError:
    from map_family_identity import validate_map_family

SCHEMA = "EDF6_MAP_TOOLS_RUNTIME_TEST_KIT_V1"
MANIFEST_NAME = "RUNTIME_TEST_KIT_MANIFEST.json"
DEFAULT_CARRIER_PACK = "MissionPack09"
DEFAULT_CARRIER_FAMILY = "IG_FLOATINGISLANDS01"
DEFAULT_CARRIER_PROFILE = "fine"
_SAFE_PACK_RE = re.compile(r"^MissionPack[0-9]{2}$")
_SAFE_PROFILE_RE = re.compile(r"^[A-Za-z0-9_]+$")
_RUNTIME_SCRIPT = r'''#!/usr/bin/env python3
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, sys
from pathlib import Path

PACK=Path(__file__).resolve().parent.parent
MANIFEST_PATH=PACK/'RUNTIME_TEST_KIT_MANIFEST.json'
STATE=PACK/'State'; PREP=STATE/'Prepared'; BACK=STATE/'Backup'; PREPJSON=STATE/'PRECHECK.json'; ACTIVE=STATE/'ACTIVE_RUNTIME_TEST.json'
LOAD_RE=re.compile(rb'(LoadMap\s*\(\s*")([^"]+)("\s*,\s*")([^"]+)(")',re.I)

def fail(msg):
    print('ERROR:',msg,file=sys.stderr);raise SystemExit(1)

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def loadj(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def writej(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,indent=2,sort_keys=True,ensure_ascii=False)+'\n',encoding='utf-8')

def game_root(arg=None):
    if arg:return Path(arg).expanduser().resolve()
    env=os.environ.get('EDF6_GAME_ROOT','').strip()
    if env:return Path(env).expanduser().resolve()
    return PACK.parent.resolve()

def manifest():
    if not MANIFEST_PATH.is_file():fail('Runtime Test Kit manifest is missing')
    m=loadj(MANIFEST_PATH)
    if m.get('schema')!='EDF6_MAP_TOOLS_RUNTIME_TEST_KIT_V1':fail('Unsupported Runtime Test Kit schema')
    return m

def verify_payload(m):
    payload=PACK/'Payload'
    rows=m.get('payload') or []
    if not rows:fail('Kit payload is empty')
    seen=set()
    for r in rows:
        rel=r.get('kit_rel');target=r.get('target_rel')
        if not isinstance(rel,str) or not isinstance(target,str):fail('Invalid payload manifest row')
        if rel in seen:fail('Duplicate kit payload path: '+rel)
        seen.add(rel);p=PACK/Path(*rel.split('/'))
        if not p.is_file():fail('Payload file missing: '+rel)
        if p.stat().st_size!=int(r.get('bytes',-1)) or sha(p)!=r.get('sha256'):fail('Payload drift: '+rel)
        parts=Path(target).parts
        if not parts or parts[0].casefold()!='mods' or len(parts)<3:fail('Unsafe target path: '+target)
        if any(x in ('','.','..') for x in parts):fail('Unsafe target path: '+target)
    return rows

def _matching_loads(data,old_ref,old_profile):
    hits=[]
    for m in LOAD_RE.finditer(data):
        ref=m.group(2).decode('ascii','ignore');prof=m.group(4).decode('ascii','ignore')
        if ref.casefold()==old_ref.casefold() and prof.casefold()==old_profile.casefold():hits.append(m.span())
    return hits

def _rewrite_loads(data,old_ref,old_profile,new_ref,new_profile):
    count=0
    def sub(m):
        nonlocal count
        ref=m.group(2).decode('ascii','ignore');prof=m.group(4).decode('ascii','ignore')
        if ref.casefold()!=old_ref.casefold() or prof.casefold()!=old_profile.casefold():return m.group(0)
        count+=1
        return m.group(1)+new_ref.encode('ascii')+m.group(3)+new_profile.encode('ascii')+m.group(5)
    return LOAD_RE.sub(sub,data),count

def _carrier_rows(game,m,prepare=False):
    c=m['carrier'];root=game/'Mods'/'MISSION'/c['mission_pack']
    if not root.is_dir():fail('Carrier mission pack missing: '+str(root))
    old_ref=c['old_map_ref'];old_profile=c['old_profile'];new_ref=c['new_map_ref'];new_profile=c['new_profile']
    rows=[]
    for p in sorted(root.rglob('*.AC'),key=lambda q:str(q).casefold()):
        b=p.read_bytes();hits=_matching_loads(b,old_ref,old_profile)
        if not hits:continue
        nb,n=_rewrite_loads(b,old_ref,old_profile,new_ref,new_profile)
        if n!=len(hits):fail('Carrier rewrite count mismatch: '+str(p))
        if _matching_loads(nb,old_ref,old_profile) and (old_ref.casefold()!=new_ref.casefold() or old_profile.casefold()!=new_profile.casefold()):fail('Old carrier LoadMap survived rewrite: '+str(p))
        if len(_matching_loads(nb,new_ref,new_profile))<n:fail('New carrier LoadMap validation failed: '+str(p))
        rel=p.relative_to(game).as_posix();row={'rel':rel,'hits':n,'before_sha256':sha(p),'before_bytes':len(b),'after_sha256':hashlib.sha256(nb).hexdigest(),'after_bytes':len(nb)}
        rows.append(row)
        if prepare:
            out=PREP/Path(*rel.split('/'));out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(nb)
    if not rows:fail('No carrier LoadMap("'+old_ref+'", "'+old_profile+'") found under '+str(root)+'. No game file changed.')
    return rows

def _target_snapshot(game,rows):
    out=[]
    for r in rows:
        p=game/Path(*r['target_rel'].split('/'))
        if p.is_file():out.append({'rel':r['target_rel'],'exists':True,'sha256':sha(p),'bytes':p.stat().st_size})
        elif p.exists():fail('Target exists but is not a regular file: '+str(p))
        else:out.append({'rel':r['target_rel'],'exists':False})
    return out

def _other_active_kits(game):
    out=[]
    for p in game.glob('_EDF6_MAPTOOLS_RUNTIME_TEST_*'):
        if p.resolve()==PACK.resolve():continue
        if (p/'State'/'ACTIVE_RUNTIME_TEST.json').is_file():out.append(str(p))
    return out

def precheck(game):
    if ACTIVE.exists():fail('This Runtime Test Kit is already active; restore it first.')
    m=manifest();payload=verify_payload(m)
    others=_other_active_kits(game)
    if others:fail('Another Map Tools Runtime Test Kit is active: '+', '.join(others))
    if not (game/'Mods'/'MAP').is_dir():fail('Mods/MAP directory is missing under game root: '+str(game))
    if STATE.exists():shutil.rmtree(STATE)
    PREP.mkdir(parents=True)
    carriers=_carrier_rows(game,m,prepare=True)
    snap=_target_snapshot(game,payload)
    q={'schema':'EDF6_MAP_TOOLS_RUNTIME_TEST_PRECHECK_V1','status':'PASS','kit_manifest_sha256':sha(MANIFEST_PATH),'game_root':str(game),'payload':payload,'target_before':snap,'carrier_before':carriers}
    writej(PREPJSON,q)
    print('PRECHECK PASS: payload, game targets and carrier mission are consistent.')
    print('Prepared carrier AC rewrite(s):',len(carriers),'files /',sum(x['hits'] for x in carriers),'LoadMap call(s).')
    print('No game file changed.')

def _verify_precheck_current(game,q,m):
    if sha(MANIFEST_PATH)!=q['kit_manifest_sha256']:fail('Kit manifest changed after PRECHECK')
    verify_payload(m)
    now={x['rel']:x for x in _target_snapshot(game,q['payload'])}
    for before in q['target_before']:
        cur=now[before['rel']]
        if bool(cur['exists'])!=bool(before['exists']):fail('Target existence changed after PRECHECK: '+before['rel'])
        if before['exists'] and (cur['sha256']!=before['sha256'] or cur['bytes']!=before['bytes']):fail('Target file changed after PRECHECK: '+before['rel'])
    for x in q['carrier_before']:
        cur=game/Path(*x['rel'].split('/'));prep=PREP/Path(*x['rel'].split('/'))
        if not cur.is_file() or sha(cur)!=x['before_sha256'] or cur.stat().st_size!=x['before_bytes']:fail('Carrier AC changed after PRECHECK: '+x['rel'])
        if not prep.is_file() or sha(prep)!=x['after_sha256'] or prep.stat().st_size!=x['after_bytes']:fail('Prepared carrier AC missing/drifted: '+x['rel'])

def install(game):
    if ACTIVE.exists():fail('Runtime Test Kit already active.')
    if not PREPJSON.is_file():fail('Run PRECHECK.cmd first.')
    m=manifest();q=loadj(PREPJSON);_verify_precheck_current(game,q,m)
    if BACK.exists():fail('Stale backup exists; use CANCEL_PRECHECK or restore previous active kit state.')
    BACK.mkdir(parents=True)
    try:
        # Backup all pre-existing target files and every carrier file before publication.
        for x in q['target_before']:
            if x['exists']:
                src=game/Path(*x['rel'].split('/'));dst=BACK/Path(*x['rel'].split('/'));dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
                if sha(dst)!=x['sha256']:raise RuntimeError('target backup verification failed: '+x['rel'])
        for x in q['carrier_before']:
            src=game/Path(*x['rel'].split('/'));dst=BACK/Path(*x['rel'].split('/'));dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
            if sha(dst)!=x['before_sha256']:raise RuntimeError('carrier backup verification failed: '+x['rel'])
        # Publish runtime resources.
        for r in q['payload']:
            src=PACK/Path(*r['kit_rel'].split('/'));dst=game/Path(*r['target_rel'].split('/'));dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
        # Publish prepared carrier patches.
        for x in q['carrier_before']:
            shutil.copy2(PREP/Path(*x['rel'].split('/')),game/Path(*x['rel'].split('/')))
        # Verify publication before active marker is committed.
        for r in q['payload']:
            dst=game/Path(*r['target_rel'].split('/'))
            if not dst.is_file() or sha(dst)!=r['sha256'] or dst.stat().st_size!=r['bytes']:raise RuntimeError('published payload mismatch: '+r['target_rel'])
        for x in q['carrier_before']:
            dst=game/Path(*x['rel'].split('/'))
            if not dst.is_file() or sha(dst)!=x['after_sha256'] or dst.stat().st_size!=x['after_bytes']:raise RuntimeError('published carrier mismatch: '+x['rel'])
        active={'schema':'EDF6_MAP_TOOLS_RUNTIME_TEST_ACTIVE_V1','status':'ACTIVE','kit_manifest_sha256':q['kit_manifest_sha256'],'payload':q['payload'],'target_before':q['target_before'],'carrier':q['carrier_before'],'map_family':m['map_family'],'weather_profile':m['weather_profile']}
        writej(ACTIVE,active)
    except Exception as exc:
        # Roll back every touched file to exact pre-install state.
        for x in q['carrier_before']:
            b=BACK/Path(*x['rel'].split('/'));dst=game/Path(*x['rel'].split('/'))
            if b.is_file():shutil.copy2(b,dst)
        before={x['rel']:x for x in q['target_before']}
        for r in q['payload']:
            dst=game/Path(*r['target_rel'].split('/'));b=BACK/Path(*r['target_rel'].split('/'));old=before[r['target_rel']]
            if old['exists'] and b.is_file():shutil.copy2(b,dst)
            elif not old['exists'] and dst.exists() and dst.is_file():dst.unlink()
        print('INSTALL ROLLED BACK:',exc,file=sys.stderr);raise
    print('INSTALL PASS: exact Build payload is active in Mods/MAP and carrier LoadMap points to',m['map_family'],m['weather_profile'])
    print('Run CHECK_STATUS.cmd, then EDF6 -> Offline ->',m['carrier']['mission_pack'],'-> mission 1.')

def status(game):
    m=manifest()
    if ACTIVE.is_file():
        s=loadj(ACTIVE)
        if sha(MANIFEST_PATH)!=s['kit_manifest_sha256']:fail('Kit manifest drift while active')
        for r in s['payload']:
            p=game/Path(*r['target_rel'].split('/'))
            if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=r['bytes']:fail('Active runtime payload drift: '+r['target_rel'])
        for x in s['carrier']:
            p=game/Path(*x['rel'].split('/'))
            if not p.is_file() or sha(p)!=x['after_sha256'] or p.stat().st_size!=x['after_bytes']:fail('Active carrier drift: '+x['rel'])
        print('ACTIVE PASS:',m['map_family'],'/',m['weather_profile'],'payload and carrier hashes verified.')
        return
    if PREPJSON.is_file():
        q=loadj(PREPJSON);_verify_precheck_current(game,q,m);print('PRECHECKED PASS: no game changes published yet.');return
    print('NOT ACTIVE: this Runtime Test Kit has not changed the game.')

def restore(game):
    if not ACTIVE.is_file() or not BACK.is_dir():fail('Active marker/backup missing; refusing restore.')
    s=loadj(ACTIVE)
    # Fail closed if anything changed after INSTALL.
    for r in s['payload']:
        p=game/Path(*r['target_rel'].split('/'))
        if not p.is_file() or sha(p)!=r['sha256'] or p.stat().st_size!=r['bytes']:fail('Active runtime payload drift; refusing restore: '+r['target_rel'])
    for x in s['carrier']:
        p=game/Path(*x['rel'].split('/'))
        if not p.is_file() or sha(p)!=x['after_sha256'] or p.stat().st_size!=x['after_bytes']:fail('Active carrier drift; refusing restore: '+x['rel'])
    before={x['rel']:x for x in s['target_before']}
    # Verify backups first.
    for rel,x in before.items():
        if x['exists']:
            b=BACK/Path(*rel.split('/'))
            if not b.is_file() or sha(b)!=x['sha256'] or b.stat().st_size!=x['bytes']:fail('Backup drift: '+rel)
    for x in s['carrier']:
        b=BACK/Path(*x['rel'].split('/'))
        if not b.is_file() or sha(b)!=x['before_sha256'] or b.stat().st_size!=x['before_bytes']:fail('Carrier backup drift: '+x['rel'])
    # Restore exact old state.
    for x in s['carrier']:
        shutil.copy2(BACK/Path(*x['rel'].split('/')),game/Path(*x['rel'].split('/')))
    for r in s['payload']:
        rel=r['target_rel'];dst=game/Path(*rel.split('/'));old=before[rel]
        if old['exists']:shutil.copy2(BACK/Path(*rel.split('/')),dst)
        else:
            if dst.is_file():dst.unlink()
    # Verify restored state.
    for rel,x in before.items():
        p=game/Path(*rel.split('/'))
        if x['exists']:
            if not p.is_file() or sha(p)!=x['sha256'] or p.stat().st_size!=x['bytes']:fail('Restore verification failed: '+rel)
        elif p.exists():fail('Restore should have removed candidate-only path: '+rel)
    for x in s['carrier']:
        p=game/Path(*x['rel'].split('/'))
        if sha(p)!=x['before_sha256'] or p.stat().st_size!=x['before_bytes']:fail('Carrier restore verification failed: '+x['rel'])
    shutil.rmtree(STATE)
    print('RESTORE PASS: exact pre-test map files and carrier mission bytes restored.')

def cancel(game):
    if ACTIVE.exists():fail('Kit is active; use RESTORE.cmd, not CANCEL_PRECHECK.cmd.')
    if STATE.exists():shutil.rmtree(STATE)
    print('CANCEL PASS: prepared state removed; no game files changed.')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('command',choices=('precheck','install','status','restore','cancel'));ap.add_argument('--game-root')
    a=ap.parse_args();g=game_root(a.game_root)
    {'precheck':precheck,'install':install,'status':status,'restore':restore,'cancel':cancel}[a.command](g)
if __name__=='__main__':main()
'''


class RuntimeTestKitError(ValueError):
    pass


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_json(path: Path, label: str) -> dict:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise RuntimeTestKitError(f"{label} is not readable JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeTestKitError(f"{label} root must be an object")
    return value


def _safe_pack(value: object) -> str:
    v = str(value or "").strip()
    if not _SAFE_PACK_RE.fullmatch(v):
        raise RuntimeTestKitError("carrier mission pack must match MissionPackNN")
    return v


def _safe_profile(value: object, label: str = "weather profile") -> str:
    v = str(value or "").strip().lower()
    if not v or not _SAFE_PROFILE_RE.fullmatch(v):
        raise RuntimeTestKitError(f"{label} must use letters/digits/_ only")
    return v


def _resource_rows(build_dir: Path, report: dict) -> list[dict]:
    rows = []
    files = report.get("files") or {}
    if not isinstance(files, dict) or not files:
        raise RuntimeTestKitError("BUILD_REPORT files must be a non-empty object")
    for name, meta in sorted(files.items(), key=lambda kv: kv[0].casefold()):
        if not isinstance(name, str) or not name or Path(name).name != name or any(x in name for x in ("/", "\\")):
            raise RuntimeTestKitError(f"unsafe BUILD_REPORT resource name: {name!r}")
        p = build_dir / name
        if not p.is_file():
            raise RuntimeTestKitError(f"BUILD_REPORT resource missing: {name}")
        actual_sha = _sha(p); actual_bytes = p.stat().st_size
        if isinstance(meta, dict):
            if meta.get("sha256") and str(meta["sha256"]).lower() != actual_sha:
                raise RuntimeTestKitError(f"BUILD_REPORT hash mismatch: {name}")
            if meta.get("bytes") is not None and int(meta["bytes"]) != actual_bytes:
                raise RuntimeTestKitError(f"BUILD_REPORT size mismatch: {name}")
        rows.append({
            "name": name,
            "source": str(p),
            "kit_rel": f"Payload/Mods/MAP/{name}",
            "target_rel": f"Mods/MAP/{name}",
            "sha256": actual_sha,
            "bytes": actual_bytes,
        })
    return rows


def _deterministic_zip(src_root: Path, out_zip: Path) -> dict:
    src_root = Path(src_root); out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists(): out_zip.unlink()
    files = sorted((p for p in src_root.rglob("*") if p.is_file()), key=lambda p: p.relative_to(src_root).as_posix().casefold())
    # Runtime kits are intentionally self-contained folders extracted next to Mods.
    # Keep the package root in archive paths; otherwise Tools/Payload would spill
    # directly into the game root and PACK.parent would resolve incorrectly.
    prefix = src_root.name
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_STORED) as z:
        for p in files:
            rel = f"{prefix}/{p.relative_to(src_root).as_posix()}"
            info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o100644 << 16
            z.writestr(info, p.read_bytes())
    with zipfile.ZipFile(out_zip, "r") as z:
        bad = z.testzip()
        if bad is not None: raise RuntimeTestKitError(f"runtime kit ZIP CRC failure: {bad}")
    return {"path": str(out_zip), "sha256": _sha(out_zip), "bytes": out_zip.stat().st_size, "entries": len(files)}


def _cmd(command: str) -> bytes:
    text = (
        "@echo off\r\n"
        "setlocal\r\n"
        "cd /d \"%~dp0\"\r\n"
        "where python >nul 2>nul\r\n"
        "if errorlevel 1 (\r\n"
        "  echo ERROR: python was not found in PATH.\r\n"
        "  pause\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        f"python \"%~dp0Tools\\RuntimeTestKit.py\" {command}\r\n"
        "set \"RC=%ERRORLEVEL%\"\r\n"
        "echo.\r\n"
        "if not \"%RC%\"==\"0\" echo FAILED with exit code %RC%.\r\n"
        "pause\r\n"
        "exit /b %RC%\r\n"
    )
    return text.encode("ascii")


def build_runtime_test_kit(project_path: Path, build_dir: Path, out_zip: Path | None = None, *,
                           carrier_pack: str = DEFAULT_CARRIER_PACK,
                           carrier_family: str = DEFAULT_CARRIER_FAMILY,
                           carrier_profile: str = DEFAULT_CARRIER_PROFILE,
                           addon_version: str = "0.6.8") -> dict:
    project_path = Path(project_path).resolve(); build_dir = Path(build_dir).resolve()
    if not project_path.is_file(): raise RuntimeTestKitError(f"project.json missing: {project_path}")
    if not build_dir.is_dir(): raise RuntimeTestKitError(f"Build directory missing: {build_dir}")
    project = _load_json(project_path, "project.json")
    report_path = build_dir / "BUILD_REPORT.json"; report = _load_json(report_path, "BUILD_REPORT.json")
    if report.get("status") != "PASS": raise RuntimeTestKitError("Runtime Test Kit requires BUILD_REPORT status PASS")
    pmeta = project.get("project") or {}
    if not isinstance(pmeta, dict): raise RuntimeTestKitError("project metadata is invalid")
    family = validate_map_family(pmeta.get("map_family"))
    fid = report.get("family_identity")
    if isinstance(fid, dict) and fid.get("product_family") != family:
        raise RuntimeTestKitError("BUILD_REPORT family_identity disagrees with project.map_family")
    weather = report.get("weather") or {}
    if not isinstance(weather, dict): raise RuntimeTestKitError("BUILD_REPORT weather is invalid")
    weather_profile = _safe_profile(weather.get("profile") or "fine", "BUILD_REPORT weather.profile")
    pack = _safe_pack(carrier_pack); old_family = validate_map_family(carrier_family, "carrier family"); old_profile = _safe_profile(carrier_profile, "carrier profile")
    resources = _resource_rows(build_dir, report)

    # A kit is an install wrapper around the already-qualified Build. It must never
    # mutate or rewrite the Build resources themselves.
    with tempfile.TemporaryDirectory(prefix="edf6_runtime_kit_") as td:
        stage = Path(td) / f"_EDF6_MAPTOOLS_RUNTIME_TEST_{family}"
        (stage / "Payload" / "Mods" / "MAP").mkdir(parents=True)
        (stage / "Tools").mkdir(parents=True)
        (stage / "Evidence").mkdir(parents=True)
        for row in resources:
            shutil.copy2(Path(row["source"]), stage / Path(*row["kit_rel"].split("/")))
        evidence_names = ["BUILD_REPORT.json", "EDF6_MAP_TOOLS_WORKSPACE.json", "EDF6_MAPPER_WORKFLOW_REPORT.json"]
        evidence = []
        for name in evidence_names:
            p = build_dir / name
            if p.is_file():
                dst = stage / "Evidence" / name; shutil.copy2(p, dst)
                evidence.append({"name": name, "sha256": _sha(dst), "bytes": dst.stat().st_size})
        shutil.copy2(project_path, stage / "Evidence" / "project.json")
        evidence.append({"name": "project.json", "sha256": _sha(stage / "Evidence" / "project.json"), "bytes": (stage / "Evidence" / "project.json").stat().st_size})
        manifest = {
            "schema": SCHEMA,
            "status": "OFFLINE_PREPARED__NOT_RUNTIME_QUALIFIED_FOR_EXACT_BUILD",
            "producer": {"name": "EDF6 Map Tools", "addon_version": str(addon_version)},
            "project": {"id": pmeta.get("id"), "display_name": pmeta.get("display_name")},
            "map_family": family,
            "weather_profile": weather_profile,
            "payload": [{k: r[k] for k in ("kit_rel", "target_rel", "sha256", "bytes")} for r in resources],
            "carrier": {
                "mission_pack": pack,
                "old_family": old_family,
                "old_profile": old_profile,
                "old_map_ref": f"app:/Map/{old_family.lower()}.mac",
                "new_map_ref": f"app:/Map/{family.lower()}.mac",
                "new_profile": weather_profile,
                "policy": "patch only LoadMap calls matching old map ref + old profile; no mission payload bundled",
            },
            "evidence": evidence,
            "transaction": {
                "precheck_changes_game": False,
                "install_backup_before_publish": True,
                "status_exact_hash_verification": True,
                "restore_fail_closed_on_drift": True,
                "restore_preexisting_targets_or_remove_candidate_only_paths": True,
            },
            "runtime_boundary": "MECHANISM_AUTHORITY_INHERITED__EXACT_CURRENT_BUILD_RUNTIME_SMOKE_PENDING",
        }
        (stage / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        (stage / "Tools" / "RuntimeTestKit.py").write_text(_RUNTIME_SCRIPT, encoding="utf-8", newline="\n")
        for name, cmd in (("PRECHECK.cmd", "precheck"), ("INSTALL.cmd", "install"), ("CHECK_STATUS.cmd", "status"), ("RESTORE.cmd", "restore"), ("CANCEL_PRECHECK.cmd", "cancel")):
            (stage / name).write_bytes(_cmd(cmd))
        checklist = f"""EDF6 Map Tools Runtime Test Kit\n\nProject: {pmeta.get('display_name') or pmeta.get('id')}\nMap family: {family}\nWeather profile: {weather_profile}\nCarrier: Offline -> {pack} -> mission 1\n\nThis package contains ONLY the exact Map Tools Build resources plus transaction tooling/evidence.\nIt does NOT contain or replace a native/vanilla EDF6 mission. PRECHECK searches your existing map-authoring carrier and prepares only LoadMap calls that currently target {old_family} / {old_profile}.\n\nUse\n===\n1. Close EDF6.\n2. Extract the folder `_EDF6_MAPTOOLS_RUNTIME_TEST_{family}` directly into the EDF6 game directory, next to `Mods`.\n3. Run PRECHECK.cmd. It must say PASS and `No game file changed.`\n4. Run INSTALL.cmd.\n5. Run CHECK_STATUS.cmd.\n6. Launch EDF6 -> Offline -> {pack} -> mission 1.\n7. Observe the map. Keep the Build's EDF6_MAP_TOOLS_DIAGNOSTIC_BUNDLE.zip and a fresh errordbg_log if anything fails.\n8. Close EDF6. Run RESTORE.cmd. It must report exact restoration PASS.\n\nSafety\n======\n- INSTALL backs up every pre-existing target file and every patched carrier AC before publication.\n- RESTORE refuses to proceed if active or backup bytes drift.\n- Target files that did not exist before the test are removed on restore; pre-existing target files are restored byte-exact.\n- Another active Map Tools runtime-test kit blocks PRECHECK.\n- The kit uses `python`, never the Windows `py` launcher.\n\nAcceptance baseline\n===================\n- mission reaches gameplay without a new load/crash regression;\n- authored visuals/materials/collision are present;\n- generated move_limit behaves as authored;\n- packaged LOW/HIGH navigation resources load;\n- weather profile `{weather_profile}` loads;\n- for multi-tile debug: cross at least one seam in both directions and repath back;\n- for Native Props: native visual/collision/destruction remains native at the authored placement.\n\nRuntime honesty: this kit is offline-qualified packaging. A PASS in EDF6 is still required before claiming exact-current-build runtime qualification.\n"""
        (stage / "README_RUNTIME_TEST_PL.txt").write_text(checklist, encoding="utf-8", newline="\r\n")
        observation = {
            "schema": "EDF6_MAP_TOOLS_RUNTIME_OBSERVATION_V1",
            "map_family": family,
            "weather_profile": weather_profile,
            "carrier": f"{pack}/mission1",
            "result": "UNTESTED",
            "checks": {
                "reaches_gameplay": None,
                "visuals_materials": None,
                "collision": None,
                "move_limit": None,
                "navigation_load": None,
                "bidirectional_seam_if_multitile": None,
                "weather": None,
                "native_props_if_present": None,
            },
            "notes": "",
            "errordbg_log_retained": False,
        }
        (stage / "RUNTIME_OBSERVATION_TEMPLATE.json").write_text(json.dumps(observation, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if out_zip is None: out_zip = build_dir / f"EDF6_RUNTIME_TEST_KIT_{family}.zip"
        out_zip = Path(out_zip).resolve()
        z = _deterministic_zip(stage, out_zip)
    stable_zip = {"name": Path(z["path"]).name, "sha256": z["sha256"], "bytes": z["bytes"], "entries": z["entries"]}
    sidecar = {
        "schema": "EDF6_MAP_TOOLS_RUNTIME_TEST_KIT_REPORT_V1",
        "status": "PASS_OFFLINE_RUNTIME_TEST_KIT",
        "map_family": family,
        "weather_profile": weather_profile,
        "carrier": {"mission_pack": pack, "family": old_family, "profile": old_profile},
        "resource_count": len(resources),
        "runtime_test_kit": stable_zip,
        "runtime_boundary": "NO_EDF6_RUNTIME_CLAIM_FOR_EXACT_CURRENT_BUILD",
    }
    (build_dir / "EDF6_RUNTIME_TEST_KIT_REPORT.json").write_text(json.dumps(sidecar, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "schema": SCHEMA,
        "status": "PASS_OFFLINE_RUNTIME_TEST_KIT",
        "map_family": family,
        "weather_profile": weather_profile,
        "carrier_pack": pack,
        "carrier_family": old_family,
        "carrier_profile": old_profile,
        "resource_count": len(resources),
        "runtime_test_kit": z,
        "report": str(build_dir / "EDF6_RUNTIME_TEST_KIT_REPORT.json"),
        "runtime_boundary": "NO_EDF6_RUNTIME_CLAIM_FOR_EXACT_CURRENT_BUILD",
    }


__all__ = [
    "SCHEMA", "MANIFEST_NAME", "RuntimeTestKitError", "build_runtime_test_kit",
    "DEFAULT_CARRIER_PACK", "DEFAULT_CARRIER_FAMILY", "DEFAULT_CARRIER_PROFILE",
]
