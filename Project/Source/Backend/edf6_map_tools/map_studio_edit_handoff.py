from __future__ import annotations

# EDF6_MAP_STUDIO_EDIT_HANDOFF_V1
# Editor-integration sidecar only. It does not alter EDF6 map output or Workspace V1.

import hashlib
import json
from pathlib import Path

import bpy

SCHEMA = 'EDF6_MAP_STUDIO_EDIT_HANDOFF_V1'
FILENAME = 'EDF6_MAP_STUDIO_EDIT_HANDOFF.json'


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _resolved_existing_file(raw: str) -> Path | None:
    raw = str(raw or '').strip()
    if not raw:
        return None
    try:
        p = Path(raw).expanduser().resolve()
    except Exception:
        return None
    return p if p.is_file() else None


def build_edit_handoff_document(context, workspace_manifest: Path, source_dirty: bool | None = None) -> dict:
    """Build the optional Mission -> Map editor launch contract.

    The workspace manifest remains the read-only semantic handoff. This sidecar only
    records how the producing Map Studio instance can reopen its saved authoring file.
    Mission Studio must never infer or synthesize an executable/CLI contract itself.
    """
    manifest = Path(workspace_manifest).resolve()
    if not manifest.is_file():
        raise FileNotFoundError(manifest)

    scene = context.scene
    st = scene.edf6_map
    project_file = _resolved_existing_file(getattr(bpy.data, 'filepath', ''))
    executable = _resolved_existing_file(getattr(bpy.app, 'binary_path', ''))
    source_dirty = bool(getattr(bpy.data, 'is_dirty', False)) if source_dirty is None else bool(source_dirty)

    reasons = []
    if project_file is None:
        reasons.append('Map Studio authoring file is not saved to a readable .blend file.')
    elif project_file.suffix.casefold() != '.blend':
        reasons.append('Map Studio authoring file is not a .blend file.')
    if executable is None:
        reasons.append('Current Bforartists/Blender host executable path is unavailable.')
    if project_file is not None and source_dirty:
        reasons.append('Map Studio authoring file has unsaved changes; save and rebuild before cross-editor handoff.')

    ready = not reasons
    launch = {
        'contract': 'HOST_OPEN_BLEND_V1',
        'ready': ready,
        'executable': str(executable) if executable is not None else '',
        'arguments': [str(project_file)] if project_file is not None else [],
        'project_file': str(project_file) if project_file is not None else '',
        'unavailable_reason': ' '.join(reasons),
    }
    return {
        'schema': SCHEMA,
        'status': 'PASS' if ready else 'PASS_LAUNCH_UNAVAILABLE',
        'scope': 'EDITOR_INTEGRATION_ONLY__WORKSPACE_V1_AND_MAP_OUTPUT_UNCHANGED',
        'workspace': {
            'manifest': str(manifest),
            'manifest_sha256': _sha256(manifest),
            'map_family': str(st.map_family or ''),
            'project_id': str(st.project_id or ''),
            'display_name': str(st.display_name or ''),
        },
        'source_identity': {
            'project_file': str(project_file) if project_file is not None else '',
            'project_file_sha256': _sha256(project_file) if project_file is not None and not source_dirty else '',
            'project_file_bytes': project_file.stat().st_size if project_file is not None and not source_dirty else -1,
            'freshness_verifiable': bool(project_file is not None and not source_dirty),
            'dirty_at_build': source_dirty,
            'contract': 'SAVED_BLEND_SHA256_V1',
        },
        'launch': launch,
        'consumer_rules': [
            'Verify Workspace V1 normally before using this sidecar.',
            'Verify workspace.manifest_sha256 against the selected manifest.',
            'Require the sidecar map_family to match the verified workspace map_family.',
            'Launch only the recorded executable with the recorded saved .blend argument.',
            'Do not modify Map Studio project/workspace data from Mission Studio.',
            'If ready=false, keep the existing Locate Workspace fallback and ask the user to save/rebuild in Map Studio.',
        ],
    }


def write_edit_handoff(context, workspace_manifest: Path, source_dirty: bool | None = None) -> tuple[Path, dict]:
    manifest = Path(workspace_manifest).resolve()
    doc = build_edit_handoff_document(context, manifest, source_dirty=source_dirty)
    path = manifest.parent / FILENAME
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
    return path, doc
