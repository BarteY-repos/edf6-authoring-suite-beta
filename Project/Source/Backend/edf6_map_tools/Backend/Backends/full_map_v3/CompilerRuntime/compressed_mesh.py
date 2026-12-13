"""Independent EDF6 hknpCompressedMeshShape construction from source triangles.

This module contains the source-driven mesh section/tree serializer separated
from the historical reference-assisted MAD engine.  Native EDF6 maps are used
only by external audits; this module takes geometry + already-built properties.
"""
from __future__ import annotations
import math, struct

MAX_PRIMS_PER_SECTION = 127
MAX_LOCAL_VERTS = 184
PACKED_MASK = 2047  # 11 bits
# Conservative reference-free rebake gate.  Cells whose source centroids do
# not agree with the inferred cell plane stay source-preserving.
REBAKE_MAX_CENTROID_ERROR = 8.0

# Runtime-accepted compressed-mesh compatibility profile.  This policy was
# isolated by controlled Desert508 A/B tests and then reproduced byte-for-byte
# by a fresh source-only rebuild.
COMPRESSED_MESH_POLICY_VERSION = "runtime-safe-conservative-unflatten-v1"
FLAT_CONVEX_POLICY = (
    "preserve deterministic source-built baseline state; allow only flat->split "
    "when final quantized geometry fails the flat-convex test; never split->flat"
)
TRIANGLE_INTERIOR_POLICY = (
    "zero compatibility bitfield by default; experimental classifier retained "
    "for research only"
)


def _f32(value):
    """Round a Python float to the exact IEEE-754 binary32 value serialized on wire."""
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def _f32_outward(value, lower):
    """Binary32 value guaranteed not to under-bound *value*."""
    rounded = _f32(value)
    if (lower and rounded <= value) or ((not lower) and rounded >= value):
        return rounded
    bits = struct.unpack("<I", struct.pack("<f", rounded))[0]
    # Coordinates in EDF maps may be signed. Move one representable float in
    # the numerically outward direction without relying on host float32 math.
    if lower:
        bits = bits + 1 if rounded < 0.0 else bits - 1
    else:
        bits = bits - 1 if rounded < 0.0 else bits + 1
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def _outward_aabb(points):
    mins = [min(p[i] for p in points) for i in range(3)]
    maxs = [max(p[i] for p in points) for i in range(3)]
    return tuple(_f32_outward(v, True) for v in mins) + tuple(
        _f32_outward(v, False) for v in maxs)



def _vsub(a, b):
    return (a[0]-b[0], a[1]-b[1], a[2]-b[2])

def _vdot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]

def _vcross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])

def _vnorm(a):
    l=math.sqrt(max(0.0,_vdot(a,a)))
    if l <= 1.0e-15:
        return None
    return (a[0]/l,a[1]/l,a[2]/l)

def _tri_equiv_oriented(a, b):
    """Same oriented triangle, allowing only cyclic rotation."""
    a=tuple(a); b=tuple(b)
    return any(a == b[k:]+b[:k] for k in range(3))

def _quad_equiv_orderings(a,b,c,d):
    """All 4-index records preserving the two logical triangle windings.

    The decoded triangles of a record (w,x,y,z) are (w,x,y) and (w,y,z).
    We allow the two source triangles to swap key order but never reverse winding.
    """
    import itertools
    src=((a,b,c),(a,c,d))
    out=[]
    for q in itertools.permutations((a,b,c,d)):
        dec=((q[0],q[1],q[2]),(q[0],q[2],q[3]))
        same=(_tri_equiv_oriented(dec[0],src[0]) and _tri_equiv_oriented(dec[1],src[1]))
        swap=(_tri_equiv_oriented(dec[0],src[1]) and _tri_equiv_oriented(dec[1],src[0]))
        if same or swap:
            out.append((0 if same else 1,q))
    return out

def _encode_quad_flat_state(indices, desired_flat, encoded_index=None):
    """Choose an equivalent primitive ordering whose serialized b>d relation carries flat state."""
    a,b,c,d=indices
    if encoded_index is None:
        encoded_index=lambda x:x
    candidates=[x for x in _quad_equiv_orderings(a,b,c,d) if ((encoded_index(x[1][1]) > encoded_index(x[1][3])) == bool(desired_flat))]
    if not candidates:
        raise AssertionError(f'cannot encode flat={desired_flat} for quad {indices}')
    # Prefer preserving subtriangle/key order, then choose deterministically.
    candidates.sort(key=lambda x:(x[0],x[1]))
    return candidates[0][1]

def _is_flat_convex_final(points, tolerance=0.01):
    """Independent geometric flat+convex test on final decoded positions.

    Uses a world-space plane-distance tolerance and rejects strongly degenerate
    triangle pairs.  This is deliberately expressed from geometry rather than
    native target payloads.
    """
    a,b,c,d=points
    ab=_vsub(b,a); ac=_vsub(c,a); ad=_vsub(d,a)
    n1=_vcross(ab,ac); n2=_vcross(ac,ad)
    l1=math.sqrt(max(0.0,_vdot(n1,n1))); l2=math.sqrt(max(0.0,_vdot(n2,n2)))
    if l1 <= 1.0e-12 or l2 <= 1.0e-12:
        return False
    if abs(_vdot(_vsub(a,d),n1))/l1 > tolerance:
        return False
    # Avoid a numerically unstable sliver paired with a much larger triangle.
    if min(l1,l2) < 0.1*max(l1,l2):
        return False
    cd=_vsub(d,c); cb=_vsub(b,c)
    return _vdot(_vcross(ab,ad),_vcross(cd,cb)) >= 0.0

def _apply_runtime_safe_flat_policy(indices, points, encoded_index=None, tolerance=0.01):
    """Apply the runtime-accepted conservative unflatten policy.

    Baseline split quads are immutable. Baseline flat quads remain flat only
    when final decoded geometry passes the independently derived flat-convex
    predicate; otherwise an equivalent split ordering is selected.
    """
    if encoded_index is None:
        encoded_index=lambda x:x
    indices=tuple(indices)
    baseline_flat = encoded_index(indices[1]) > encoded_index(indices[3])
    if not baseline_flat:
        return indices
    if _is_flat_convex_final(points,tolerance):
        return indices
    return _encode_quad_flat_state(indices,False,encoded_index)

def _build_interior_shape_keys(sections, final_by_section, angle_threshold_deg=70.0, plane_tol=1.0e-6):
    """Research-only conservative interior-edge classifier.

    Not enabled by the runtime-accepted compatibility profile.  Build a conservative, deterministic interior-edge ownership set.

    True/open boundaries and sharp edges are always retained.  Smooth internal
    edges are suppressible.  For locally conflicting convex edges we retain at
    least one owner via a deterministic maximal-independent-set pass.
    Flat-convex quad diagonals are internal to the leaf and are not exposed.
    """
    leaves=[]
    edge_map={}

    def add_tri(si,pi,key,vids,pts,kind):
        n=_vnorm(_vcross(_vsub(pts[1],pts[0]),_vsub(pts[2],pts[0])))
        if n is None:
            edges={}
        else:
            edges={}
            for e in range(3):
                u=(e); v=(e+1)%3; w=(e+2)%3
                ek=tuple(sorted((vids[u],vids[v])))
                edges[ek]=(pts[u],n,pts[w])
        idx=len(leaves); leaves.append({'si':si,'pi':pi,'key':key,'kind':kind,'edges':edges})
        for ek in edges: edge_map.setdefault(ek,[]).append(idx)
        return idx

    for si,sec in enumerate(sections):
        final_vertices, vertex_ids = final_by_section[si]
        for pi,prim in enumerate(sec['prims']):
            ids=[vertex_ids[sec['local_to_output'][prim[k]]] for k in range(4)]
            pts=[final_vertices[sec['local_to_output'][prim[k]]] for k in range(4)]
            key=(si<<8)|(pi<<1)
            if prim[2] == prim[3]:
                add_tri(si,pi,key,(ids[0],ids[1],ids[2]),(pts[0],pts[1],pts[2]),'tri')
            elif sec['local_to_output'][prim[1]] > sec['local_to_output'][prim[3]]:
                # One four-sided flat-convex leaf.  Each outer edge uses its
                # owning subtriangle plane; the diagonal is never exposed.
                n0=_vnorm(_vcross(_vsub(pts[1],pts[0]),_vsub(pts[2],pts[0])))
                n1=_vnorm(_vcross(_vsub(pts[2],pts[0]),_vsub(pts[3],pts[0])))
                edges={}
                if n0 is not None and n1 is not None:
                    specs=((0,1,2,n0),(1,2,0,n0),(2,3,0,n1),(3,0,2,n1))
                    for u,v,w,n in specs:
                        ek=tuple(sorted((ids[u],ids[v]))); edges[ek]=(pts[u],n,pts[w])
                idx=len(leaves); leaves.append({'si':si,'pi':pi,'key':key,'kind':'flatquad','edges':edges})
                for ek in edges: edge_map.setdefault(ek,[]).append(idx)
            else:
                add_tri(si,pi,key,(ids[0],ids[1],ids[2]),(pts[0],pts[1],pts[2]),'splitquad')
                add_tri(si,pi,key|1,(ids[0],ids[2],ids[3]),(pts[0],pts[2],pts[3]),'splitquad')

    eligible=[True]*len(leaves); conflicts=[set() for _ in leaves]
    cos_guard=math.cos(math.radians(angle_threshold_deg))
    for i,A in enumerate(leaves):
        if not A['edges']:
            eligible[i]=False; continue
        for ek,(pA,nA,apexA) in A['edges'].items():
            arr=edge_map.get(ek,())
            if len(arr)!=2:
                eligible[i]=False; continue
            j=arr[0] if arr[1]==i else arr[1]
            B=leaves[j]
            info=B['edges'].get(ek)
            if info is None:
                eligible[i]=False; continue
            pB,nB,apexB=info
            dn=max(-1.0,min(1.0,_vdot(nA,nB)))
            # Protect sharp creases regardless of convex/concave side.
            if dn < cos_guard:
                eligible[i]=False; continue
            ab=_vdot(nA,_vsub(apexB,pA)); ba=_vdot(nB,_vsub(apexA,pB))
            if ab < -plane_tol and ba < -plane_tol:
                conflicts[i].add(j)

    selected=[False]*len(leaves)
    # Shape-key order is deterministic and independent of source/native donors.
    for i in sorted(range(len(leaves)),key=lambda z:leaves[z]['key']):
        if eligible[i] and not any(selected[j] for j in conflicts[i]):
            selected[i]=True
    return {leaves[i]['key'] for i,v in enumerate(selected) if v}

# --------------------------------------------------------------------------
# the E6 mesh tree machinery (ported from the validated section builder)
# --------------------------------------------------------------------------

def aabb_union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]),
            max(a[3], b[3]), max(a[4], b[4]), max(a[5], b[5]))


def aabb_of_verts(verts, idxs):
    a = None
    for v in idxs:
        x, y, z = verts[v][0], verts[v][1], verts[v][2]
        a = aabb_union(a, (x, y, z, x, y, z))
    return a


def quantize_vertex(v, aabb):
    mx, my, mz = PACKED_MASK, PACKED_MASK, 1023
    out = 0
    for i, (c, mask) in enumerate(zip(v, (mx, my, mz))):
        lo = aabb[i]
        hi = aabb[i + 3]
        span = hi - lo
        f = 0.0 if span == 0 else (c - lo) / span
        f = max(0.0, min(1.0, f))
        q = int(f * mask + 0.5)
        if i == 0:
            out |= q
        elif i == 1:
            out |= q << 11
        else:
            out |= q << 22
    return out


def decode_packed_vertex(q, aabb):
    mx, my, mz = PACKED_MASK, PACKED_MASK, 1023
    x = q & mx
    y = (q >> 11) & my
    z = (q >> 22) & mz
    def d(lo, hi, v, m):
        return lo + (hi - lo) * v / m
    return (d(aabb[0], aabb[3], x, mx),
            d(aabb[1], aabb[4], y, my),
            d(aabb[2], aabb[5], z, mz))


# EDF.dll decodes Aabb4/Aabb5 nodes as squared nibbles times float32(1/226), one binary32
# operation at a time: e=(hi-lo)*k, lo+(a*a)*e, hi-(b*b)*e. A child is relative to its
# parent's decoded box; the root to the domain.
TREE_SCALE = _f32(1.0 / 226.0)


def decode_node_xyz(parent, xyz):
    """The box EDF6 reconstructs from a node's three bytes inside a decoded parent box."""
    lo, hi = [], []
    for i in range(3):
        extent = _f32(_f32(parent[3 + i] - parent[i]) * TREE_SCALE)
        a, b = xyz[i] >> 4, xyz[i] & 15
        lo.append(_f32(_f32(a * a * extent) + parent[i]))
        hi.append(_f32(parent[3 + i] - _f32(b * b * extent)))
    return tuple(lo + hi)


def pack_node_xyz(parent, child):
    """Tightest nibbles whose game-decoded box still contains *child*."""
    xyz = [0, 0, 0]
    for i in range(3):
        extent = _f32(_f32(parent[3 + i] - parent[i]) * TREE_SCALE)
        if not extent > 0.0:
            continue

        def largest(fits, room):
            n = min(15, int(math.sqrt(max(0.0, room) / extent)) + 1)
            while n > 0 and not fits(n):
                n -= 1
            return n
        a = largest(lambda n: _f32(_f32(n * n * extent) + parent[i]) <= child[i],
                    child[i] - parent[i])
        b = largest(lambda n: _f32(parent[3 + i] - _f32(n * n * extent)) >= child[3 + i],
                    parent[3 + i] - child[3 + i])
        xyz[i] = a << 4 | b
    return xyz


def build_aabb_tree(leaves):
    nodes = []
    leaf_pos = {}

    def build(indices):
        sub = None
        for ix in indices:
            sub = aabb_union(sub, leaves[ix][0])
        node_idx = len(nodes)
        nodes.append(None)
        if len(indices) == 1:
            data = leaves[indices[0]][1]
            leaf_pos[data] = node_idx
            nodes[node_idx] = (sub, False, data)
            return node_idx
        cxs = []
        for ix in indices:
            a = leaves[ix][0]
            cxs.append(((a[0] + a[3]) / 2, (a[1] + a[4]) / 2, (a[2] + a[5]) / 2, ix))
        ext = (sub[3] - sub[0], sub[4] - sub[1], sub[5] - sub[2])
        axis = max(range(3), key=lambda a: ext[a])
        cxs.sort(key=lambda c: c[axis])
        half = len(cxs) // 2
        left = [c[3] for c in cxs[:half]]
        right = [c[3] for c in cxs[half:]]
        li = build(left)
        ri = build(right)
        delta = ri - node_idx
        nodes[node_idx] = (sub, True, delta)
        return node_idx

    if not leaves:
        return [], {}
    build(list(range(len(leaves))))
    return nodes, leaf_pos


def refit_tree(nodes, leaf_boxes):
    """Same topology, boxes rebuilt bottom-up from the final leaf boxes."""
    out = list(nodes)
    for index in range(len(nodes) - 1, -1, -1):
        _box, internal, data = nodes[index]
        box = (aabb_union(out[index + 1][0], out[index + data][0]) if internal
               else leaf_boxes[data])
        out[index] = (box, internal, data)
    return out


def encode_tree_nodes(nodes, domain, four_byte=False):
    """Preorder Aabb4/Aabb5 bytes; every node is packed against its decoded parent."""
    out = bytearray()
    decoded = {0: tuple(_f32(v) for v in domain)}
    for index, (box, internal, data) in enumerate(nodes):
        xyz = [0, 0, 0]
        if index:
            xyz = pack_node_xyz(decoded[index], box)
        here = decode_node_xyz(decoded[index], xyz)
        if internal:
            decoded[index + 1] = decoded[index + data] = here
        if four_byte:
            tail = bytes([(data | 1) if internal else (data << 1) & 0xFE])
        elif internal:
            tail = bytes([0x80 | (data >> 9), (data >> 1) & 0xFF])
        else:
            tail = bytes([0x7F & (data >> 8), data & 0xFF])
        out += bytes(xyz) + tail
    return bytes(out)


def check_tree_nodes(payload, domain, leaf_boxes, four_byte=False):
    """Refuse a tree whose game-decoded leaves miss their final geometry."""
    size = 4 if four_byte else 5
    # The mesh domain is also the shared-vertex codec and stays nearest-rounded.
    slack = 4.0 * 2.0 ** -23 * max(1.0, *(abs(v) for v in domain))
    seen = set()
    stack = [(0, tuple(_f32(v) for v in domain))]
    while stack:
        index, parent = stack.pop()
        node = payload[index * size:(index + 1) * size]
        if len(node) != size:
            raise ValueError("compressed mesh tree node index outside its array")
        box = decode_node_xyz(parent, node)
        if four_byte:
            internal, delta, data = node[3] & 1, node[3] & 0xFE, node[3] >> 1
        else:
            internal, data = node[3] & 0x80, (node[3] & 0x7F) << 8 | node[4]
            delta = 2 * data
        if internal:
            if delta < 2:
                raise ValueError("compressed mesh tree does not advance")
            stack += [(index + 1, box), (index + delta, box)]
            continue
        leaf = leaf_boxes[data]
        if data in seen or any(box[i] > leaf[i] + slack or box[3 + i] < leaf[3 + i] - slack
                               for i in range(3)):
            raise ValueError("compressed mesh tree leaf does not contain its geometry")
        seen.add(data)
    if len(seen) != len(leaf_boxes):
        raise ValueError("compressed mesh tree does not reach every leaf")


def build_mesh_tree(verts, tris, triangle_materials=None, quad_mode=True,
                    allow_nonplanar_quads=False):
    # hkcdStaticMeshTreeBuilder defaults to exact-coordinate vertex welding.
    # Do this before Morton ordering/sectioning so shared-edge and quad
    # decisions see the same vertex identity that the SDK builder sees.
    welded_verts = []
    weld_map = {}
    remap = []
    for vertex in verts:
        key = tuple(vertex[:3])
        index = weld_map.get(key)
        if index is None:
            index = len(welded_verts)
            weld_map[key] = index
            welded_verts.append(vertex)
        remap.append(index)
    verts = welded_verts
    tris = [tuple(remap[index] for index in tri) for tri in tris]
    if triangle_materials is None:
        triangle_materials = [0] * len(tris)
    if len(triangle_materials) != len(tris):
        raise ValueError("triangle_materials length must match tris")
    n = len(tris)
    xs = [verts[i][0] for i in range(len(verts))]
    ys = [verts[i][1] for i in range(len(verts))]
    zs = [verts[i][2] for i in range(len(verts))]
    mn = (min(xs), min(ys), min(zs))
    mx = (max(xs), max(ys), max(zs))
    span = [max(mx[i] - mn[i], 1e-9) for i in range(3)]

    def morton(ti):
        c = [(verts[tris[ti][0]][i] + verts[tris[ti][1]][i] + verts[tris[ti][2]][i]) / 3.0
             for i in range(3)]
        code = 0
        for i in range(3):
            q = int((c[i] - mn[i]) / span[i] * 0xFFFFF)
            code |= q << (20 * i)
        return code

    # Havok's connectivity pass is not limited to adjacent input triangles:
    # it finds a linked triangle across any shared edge.  Build the same kind
    # of conservative candidate set here, then greedily consume each triangle
    # once.  Material tags are unavailable at this layer, so geometry tests
    # are intentionally stricter than the SDK's tag-aware test.
    def valid_quad(first_index, second_index):
        if not quad_mode or triangle_materials[first_index] != triangle_materials[second_index]:
            return False
        first, second = tris[first_index], tris[second_index]
        shared = set(first) & set(second)
        if len(shared) != 2 or len(set(first) | set(second)) != 4:
            return False
        def normal(tri):
            p, q, r = (verts[index] for index in tri)
            ux, uy, uz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
            vx, vy, vz = r[0] - p[0], r[1] - p[1], r[2] - p[2]
            return (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        n1 = normal(first)
        n2 = normal(second)
        l1 = sum(value * value for value in n1) ** 0.5
        l2 = sum(value * value for value in n2) ** 0.5
        if l1 <= 1e-12 or l2 <= 1e-12:
            return False
        # Native quad records represent a consistently wound planar pair.
        dot = sum(x * y for x, y in zip(n1, n2)) / (l1 * l2)
        if dot <= 0.0 or (not allow_nonplanar_quads and dot < 0.999):
            return False
        # Reject bow-ties/concave pairs in the plane selected by the dominant
        # normal component. The previous XZ-only assumption silently accepted
        # malformed vertical quads.
        shared = set(first) & set(second)
        edge = None
        for i in range(3):
            x, y = first[i], first[(i + 1) % 3]
            if x in shared and y in shared:
                edge = (y, x)
                break
        if edge is None:
            return False
        u, v = edge
        only_first = next(x for x in first if x not in shared)
        only_second = next(x for x in second if x not in shared)
        quad = (u, only_first, v, only_second)
        dominant = max(range(3), key=lambda axis: abs(n1[axis]))
        axes = [axis for axis in range(3) if axis != dominant]
        points = [verts[x] for x in quad]
        signs = []
        for i in range(4):
            p, q, r = points[i], points[(i + 1) % 4], points[(i + 2) % 4]
            cross = ((q[axes[0]] - p[axes[0]]) * (r[axes[1]] - q[axes[1]]) -
                     (q[axes[1]] - p[axes[1]]) * (r[axes[0]] - q[axes[0]]))
            if abs(cross) > 1e-10:
                signs.append(cross > 0)
        return not signs or all(value == signs[0] for value in signs)

    def quad_order(first, second):
        """Return a consistently wound four-index primitive order."""
        shared = set(first) & set(second)
        for i in range(3):
            x, y = first[i], first[(i + 1) % 3]
            if x in shared and y in shared:
                u, v = y, x
                only_first = next(z for z in first if z not in shared)
                only_second = next(z for z in second if z not in shared)
                return (u, only_first, v, only_second)
        return (first[0], first[1], first[2], next(z for z in second if z not in first))

    edge_to_triangles = {}
    for ti, tri in enumerate(tris):
        a, b, c = tri
        for edge in ((a, b), (b, c), (c, a)):
            edge_to_triangles.setdefault(tuple(sorted(edge)), []).append(ti)
    quad_partner = {}
    for edge, candidates in edge_to_triangles.items():
        if len(candidates) != 2:
            continue
        left, right = candidates
        if left not in quad_partner and right not in quad_partner and valid_quad(left, right):
            quad_partner[left] = right
            quad_partner[right] = left

    sections = []
    cur = None

    def flush():
        nonlocal cur
        if cur and cur["tris"]:
            sections.append(cur)
        cur = None

    # the quad units (the strip pairs) Morton-ordered — the spatial clusters
    units = []
    ti = 0
    consumed = set()
    while ti < n:
        if ti in consumed:
            ti += 1
            continue
        partner = quad_partner.get(ti)
        if partner is not None and partner not in consumed:
            ta, tb, tc = tris[ti]
            ta2, tb2, tc2 = tris[partner]
            unique = next(v for v in (ta2, tb2, tc2) if v not in (ta, tb, tc))
            cx = (verts[ta][0] + verts[tb][0] + verts[tc][0] + verts[unique][0]) / 4
            cy = (verts[ta][1] + verts[tb][1] + verts[tc][1] + verts[unique][1]) / 4
            cz = (verts[ta][2] + verts[tb][2] + verts[tc][2] + verts[unique][2]) / 4
            code = 0
            for i, c in enumerate((cx, cy, cz)):
                q = int((c - mn[i]) / span[i] * 0xFFFFF)
                code |= q << (20 * i)
            units.append((code, ti, True, partner))
            consumed.update((ti, partner))
            ti += 1
            continue
        ta, tb, tc = tris[ti]
        cx = (verts[ta][0] + verts[tb][0] + verts[tc][0]) / 3
        cy = (verts[ta][1] + verts[tb][1] + verts[tc][1]) / 3
        cz = (verts[ta][2] + verts[tb][2] + verts[tc][2]) / 3
        code = 0
        for i, c in enumerate((cx, cy, cz)):
            q = int((c - mn[i]) / span[i] * 0xFFFFF)
            code |= q << (20 * i)
        units.append((code, ti, False, None))
        consumed.add(ti)
        ti += 1
    units.sort(key=lambda u: u[0])
    # Keep the fast single-section path within the same profile as the
    # general builder. The old 255/128 shortcut bypassed EDF6-like section
    # granularity for small FMB field meshes.
    total_units = len(units)
    if len(verts) <= MAX_LOCAL_VERTS and total_units <= MAX_PRIMS_PER_SECTION:
        cur = {"tris": [], "map": {i: i for i in range(len(verts))}, "verts": list(range(len(verts)))}
        for code, ti, is_quad, partner in units:
            cur["tris"].append((ti, is_quad, partner))
        sections.append(cur)
    else:
        for code, ti, is_quad, partner in units:
            ta, tb, tc = tris[ti]
            unit_verts = (ta, tb, tc)
            if is_quad:
                ta2, tb2, tc2 = tris[partner]
                unit_verts = quad_order((ta, tb, tc), (ta2, tb2, tc2))
            needed = set(unit_verts)
            if cur is None:
                cur = {"tris": [], "map": {}, "verts": []}
            new_verts = len(cur["verts"]) + len(needed - set(cur["map"].keys()))
            current_units = len(cur["tris"])
            candidate_units = 1
            if (current_units + candidate_units > MAX_PRIMS_PER_SECTION or
                    new_verts > MAX_LOCAL_VERTS):
                flush()
                cur = {"tris": [], "map": {}, "verts": []}
            for v in unit_verts:
                if v not in cur["map"]:
                    cur["map"][v] = len(cur["verts"])
                    cur["verts"].append(v)
            cur["tris"].append((ti, is_quad, partner))
        flush()

    out_sections = []
    for si, sec in enumerate(sections):
        local_verts = [verts[v] for v in sec["verts"]]
        sec_aabb = aabb_of_verts(verts, sec["verts"])
        qverts = [quantize_vertex(v, sec_aabb) for v in local_verts]
        prims = []
        prim_aabbs = []
        for unit in sec["tris"]:
            if isinstance(unit, tuple) and len(unit) == 3 and unit[1]:
                ti, is_quad, partner = unit
                ta, tb, tc = tris[ti]
                ta2, tb2, tc2 = tris[partner]
                qa, qb, qc, qd = quad_order((ta, tb, tc), (ta2, tb2, tc2))
                la, lb, lc, ld = (sec["map"][qa], sec["map"][qb],
                                  sec["map"][qc], sec["map"][qd])
                prim_aabb = aabb_of_verts(local_verts, (la, lb, lc, ld))
                prims.append((la, lb, lc, ld, prim_aabb, triangle_materials[ti]))
                prim_aabbs.append(prim_aabb)
            else:
                ti = unit[0] if isinstance(unit, tuple) else unit
                ta, tb, tc = tris[ti]
                la, lb, lc = sec["map"][ta], sec["map"][tb], sec["map"][tc]
                prim_aabb = aabb_of_verts(local_verts, (la, lb, lc))
                prims.append((la, lb, lc, lc, prim_aabb, triangle_materials[ti]))
                prim_aabbs.append(prim_aabb)
        tree_nodes, pleaf = build_aabb_tree([(a, i) for i, a in enumerate(prim_aabbs)])
        out_sections.append({
            "verts": sec["verts"], "local_verts": local_verts,
            "qverts": qverts, "prims": prims,
            "aabb": sec_aabb, "tree": tree_nodes, "pleaf": pleaf,
            "num_keys": sum(2 if p[2] != p[3] else 1 for p in prims),
            "material_runs": [],
        })
        # PrimitiveDataRun is a contiguous local-primitive stream. Preserve
        # source material provenance where supplied; the legacy no-metadata
        # path remains one explicit value-0 run for compatibility.
        for pi, primitive in enumerate(prims):
            material = int(primitive[5])
            if (out_sections[-1]["material_runs"] and
                    out_sections[-1]["material_runs"][-1]["value"] == material and
                    out_sections[-1]["material_runs"][-1]["index"] +
                    out_sections[-1]["material_runs"][-1]["count"] == pi and
                    out_sections[-1]["material_runs"][-1]["count"] < 255):
                out_sections[-1]["material_runs"][-1]["count"] += 1
            else:
                out_sections[-1]["material_runs"].append(
                    {"value": material, "index": pi, "count": 1})
    p_leaves = [(out_sections[i]["aabb"], i) for i in range(len(out_sections))]
    _pnodes, pleaf_map = build_aabb_tree(p_leaves)
    return out_sections, _pnodes, pleaf_map, mn, mx


# --------------------------------------------------------------------------
# the E5 geometry extraction
# --------------------------------------------------------------------------

def decode_chunks(shape, r5, g):
    """Decode a hkpCompressedMeshShape into (verts, tris).

    The geometry lives in the chunks (u16-quantized vertices + u16 indices),
    the bigVertices/bigTriangles (raw u16 refs), and the transforms.
    The chunk quantization: vertex = chunk.offset + u16/65535 * (bounds.max -
    chunk.offset)."""
    verts = []

def build_simd_tree(s, sections):
    """The hkcdSimdTree (4-ary over native primitive records) from sections.
    Node 0 = the null; the root at node 1; internal data = child node
    indices; leaf data = section<<8 | (primitive-index<<1) | triangle-bit.
    Each broadphase leaf addresses a primitive record with low bit 0. For a
    quad record, low bit 1 names its second logical triangle in shape-key space
    but is not emitted as a second broadphase leaf.
    """
    import math as _m
    SENT = struct.unpack("<f", struct.pack("<I", 0x7F7FFFEE))[0]

    def union(a, b):
        if a is None:
            return b
        return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]),
                max(a[3], b[3]), max(a[4], b[4]), max(a[5], b[5]))

    # A SIMD leaf represents one primitive record, regardless of whether the
    # record is a triangle [a,b,c,c] or a quad [a,b,c,d].  Native EDF6 tiles
    # confirm this: tile 0 has 4,075 primitive records and 1,399 SIMD nodes
    # despite exposing 8,064 triangle keys. Broadphase stores only the record
    # key (low bit 0); a quad's second logical triangle is key|1 on lookup.
    leaves = []  # (key, aabb6)
    for si, sec in enumerate(sections):
        prims = sec["prims"]
        for pi, prim in enumerate(prims):
            pa = prim[4]
            key = (si << 8) | (pi << 1) | 0
            leaves.append((key, pa))

    def padded_keys(keys):
        """Fill unused leaf lanes with the native empty-key sentinel."""
        return keys + [0xFFFFFFFF] * (4 - len(keys))

    def build(items):
        aabb = None
        for _k, pa in items:
            aabb = union(aabb, pa)
        # the SDK's SMALL_RANGE_THRESHOLD = 32: the small ranges become a
        # connector node + up-to-4-key leaf nodes (the processSmallRange)
        if len(items) <= 32:
            keys = [k for k, _p in items]
            if len(keys) <= 4:
                return {"leaf": True, "keys": padded_keys(keys),
                        "leaf_aabbs": [p for _k, p in items] + [None] * (4 - len(items)),
                        "aabb": aabb}
            ax = 0
            ext = 0
            for i in range(3):
                e = aabb[3 + i] - aabb[i]
                if e > ext:
                    ext = e
                    ax = i
            items.sort(key=lambda it: (it[1][ax] + it[1][3 + ax]) / 2)
            children = []
            for k in range(0, len(keys), 4):
                chunk = items[k:k + 4]
                ca = None
                for _kk, pa in chunk:
                    ca = union(ca, pa)
                children.append({"leaf": True,
                                 "keys": padded_keys([kk for kk, _p in chunk]),
                                 "leaf_aabbs": [p for _kk, p in chunk] + [None] * (4 - len(chunk)),
                                 "aabb": ca})
            # A physical hkcdSimdTree::Node has four lanes.  The previous
            # builder returned 5..8 direct children here for 17..32 primitive
            # small ranges; serialization then silently dropped lanes > 4.
            # Fold leaf runs through as many deterministic connector levels as
            # necessary so every emitted node is traversable through <=4 lanes.
            while len(children) > 4:
                parents = []
                for start in range(0, len(children), 4):
                    group = children[start:start + 4]
                    ga = None
                    for child in group:
                        ga = union(ga, child["aabb"])
                    parents.append({"leaf": False, "children": group, "aabb": ga})
                children = parents
            return {"leaf": False, "children": children, "aabb": aabb}
        # hkcdSimdTree's fast partition splits the large range in two around
        # the largest-axis midpoint, then splits each half again using its own
        # largest axis.  The old implementation sorted once and cut four
        # median quartiles, which is not the SDK allocator's partition rule.
        def split_large(part):
            pa = None
            for _key, p_aabb in part:
                pa = union(pa, p_aabb)
            axis = max(range(3), key=lambda i: pa[3 + i] - pa[i])
            pivot = (pa[axis] + pa[axis + 3]) * 0.5
            left = [entry for entry in part
                    if (entry[1][axis] + entry[1][axis + 3]) * 0.5 <= pivot]
            right = [entry for entry in part
                     if (entry[1][axis] + entry[1][axis + 3]) * 0.5 > pivot]
            if not left or not right:
                ordered = sorted(part, key=lambda entry:
                                 (entry[1][axis] + entry[1][axis + 3]) * 0.5)
                half = max(1, len(ordered) // 2)
                left, right = ordered[:half], ordered[half:]
            return left, right

        left, right = split_large(items)
        ll, lr = split_large(left) if len(left) > 1 else (left, [])
        rl, rr = split_large(right) if len(right) > 1 else (right, [])
        children = [build(part) for part in (ll, lr, rl, rr) if part]
        return {"leaf": False, "children": children, "aabb": aabb}

    if not leaves:
        return None
    root = build(leaves)

    # Native hkcdSimdTree storage is not ordinary breadth-first order.  The
    # root and its immediate children are allocated first; each child subtree
    # is then allocated recursively in reverse child order.  For Heigen this
    # gives root children 2..5, while node 2 points to the high-ID subtree and
    # node 5 points to the low-ID subtree (1037..1040 vs 6..9).  The runtime's
    # traversal expects this allocator convention even when all indices are
    # otherwise in range.
    flat = [None, root]
    root["flat"] = 1
    if not root["leaf"]:
        for child in root["children"]:
            child["flat"] = len(flat)
            flat.append(child)

        def allocate_subtree(nd):
            if nd["leaf"]:
                return
            for child in nd["children"]:
                child["flat"] = len(flat)
                flat.append(child)
            for child in reversed(nd["children"]):
                allocate_subtree(child)

        for child in reversed(root["children"]):
            allocate_subtree(child)
    # the children's flat indices
    for nd in flat[1:]:
        if not nd["leaf"]:
            nd["child_idx"] = [c["flat"] for c in nd["children"]]

    buf = bytearray()
    for k in range(len(flat)):
        nd = flat[k]
        if nd is None:
            buf += (struct.pack("<24f", *([SENT] * 24)) +
                    struct.pack("<4I", 0, 0, 0, 0) + bytes([0]) + bytes(15))
            continue
        a = nd["aabb"]
        lx = hx = ly = hy = lz = hz = None
        if nd["leaf"]:
            data = list(nd["keys"])
            # Native empty-key lanes carry inverted sentinel bounds, not a
            # copy of the real leaf AABB.
            lx = [SENT] * 4; hx = [-SENT] * 4
            ly = [SENT] * 4; hy = [-SENT] * 4
            lz = [SENT] * 4; hz = [-SENT] * 4
            leaf_aabbs = nd.get("leaf_aabbs") or []
            for i, key in enumerate(data):
                if key != 0xFFFFFFFF and i < len(leaf_aabbs) and leaf_aabbs[i]:
                    pa = leaf_aabbs[i]
                    lx[i] = pa[0]; hx[i] = pa[3]
                    ly[i] = pa[1]; hy[i] = pa[4]
                    lz[i] = pa[2]; hz[i] = pa[5]
        else:
            lx = [SENT] * 4; hx = [SENT] * 4
            ly = [SENT] * 4; hy = [SENT] * 4
            lz = [SENT] * 4; hz = [SENT] * 4
            data = [0] * 4
            if len(nd["children"]) > 4:
                raise AssertionError(f"SIMD node has {len(nd['children'])} children; physical limit is 4")
            for i, c in enumerate(nd["children"]):
                ca = c["aabb"]
                lx[i] = ca[0]; hx[i] = ca[3]
                ly[i] = ca[1]; hy[i] = ca[4]
                lz[i] = ca[2]; hz[i] = ca[5]
                data[i] = c["flat"]
        buf += struct.pack("<24f", *(lx + hx + ly + hy + lz + hz))
        buf += struct.pack("<4I", *data)
        buf += bytes([1]) if nd["leaf"] else bytes([0])
        buf += bytes(15)
    # hknpCompressedMeshShapeData::simdTree points directly at the node run
    # in native MADs; do not add an intermediate hkcdSimdTree object here.
    return s.allocate_array("hkcdSimdTree::Node", len(flat), bytes(buf))


def shape_key_bit_width(max_key: int) -> int:
    """Native EDF6 numShapeKeyBits rule validated by R12.

    The encoded domain includes maxShapeKey itself plus the terminal/sentinel
    value, therefore the width is (maxShapeKey + 1).bit_length().
    """
    if max_key < 0:
        raise ValueError("max_key must be non-negative")
    return (max_key + 1).bit_length()


def serialize_compressed_mesh(s, verts, tris, *, property_item: int, triangle_materials=None,
                              quad_mode=True, allow_nonplanar_quads=True):
    """The E6 hknpCompressedMeshShape(Data) from the geometry."""
    sections, p_tree, pleaf_map, mn, mx = build_mesh_tree(
        verts, tris, triangle_materials=triangle_materials, quad_mode=quad_mode,
        allow_nonplanar_quads=allow_nonplanar_quads)
    num_tris = len(tris)
    num_sections = len(sections)
    last_sec = sections[-1] if sections else None
    if last_sec is None:
        return 0, 0
    last_prim_index = len(last_sec["prims"]) - 1
    last_tri_bit = 1 if last_sec["prims"][-1][2] != last_sec["prims"][-1][3] else 0
    max_key = ((num_sections - 1) << 8) | ((last_prim_index << 1) | last_tri_bit)
    # R12/native EDF6 contract: the width must represent the full shape-key
    # domain including the terminal value.  max_key.bit_length() is one bit
    # too small exactly when max_key is 2**n-1 and can alias the all-ones
    # 0xFFFFFFFF sentinel after parent-key composition.
    bits_per_key = shape_key_bit_width(max_key)

    if property_item <= 0:
        raise ValueError("compressed mesh requires an explicit source-derived property array")
    sh_item = s.allocate_object("hknpCompressedMeshShape", bytearray(52))
    md_item = s.allocate_object("hknpCompressedMeshShapeData", bytearray(128))
    # triangleIsInterior is indexed by the compressed-mesh shape key, not by
    # dense triangle ordinal. Section/primitive encoding can leave sparse key
    # holes, so its logical bit count is maxShapeKey+1.
    num_bits = max_key + 1
    n_words = (num_bits + 31) // 32
    bitfield_item = s.allocate_array("hkUint32", n_words, b"\x00" * (n_words * 4))

    all_prims = []
    all_packed = []
    all_shared_index = []
    all_shared_vertices = []
    all_runs = []
    sec_tree_payloads = []
    shared_lookup = {}
    shared_ids = {}
    shared_span = tuple(max(mx[i] - mn[i], 1e-9) for i in range(3))

    def pack_shared(vertex):
        key = tuple(vertex[:3])
        existing = shared_ids.get(key)
        if existing is not None:
            return existing
        if len(shared_ids) >= 65536:
            return None
        q = []
        for axis, bits in enumerate((21, 21, 22)):
            mask = (1 << bits) - 1
            value = round((vertex[axis] - mn[axis]) / shared_span[axis] * mask)
            q.append(max(0, min(mask, value)))
        packed = q[0] | (q[1] << 21) | (q[2] << 42)
        shared_ids[key] = len(all_shared_vertices)
        all_shared_vertices.append(packed)
        return shared_ids[key]

    for si, sec in enumerate(sections):
        local_to_output = {}
        packed_qverts = []
        shared_keys = set()
        for local_index, vertex in enumerate(sec["local_verts"]):
            key = tuple(vertex[:3])
            shared_id = shared_ids.get(key)
            if key in shared_lookup and shared_id is None:
                shared_id = pack_shared(vertex)
                if shared_id is not None:
                    shared_lookup[key] = shared_id
            if shared_id is not None:
                local_to_output[local_index] = len(sec["local_verts"])
                shared_keys.add(key)
            else:
                local_to_output[local_index] = len(packed_qverts)
                packed_qverts.append(sec["qverts"][local_index])
                shared_lookup.setdefault(key, None)
        # Native sections always retain a small packed-vertex seed.  A fully
        # shared section (possible after cross-tile welding) is not accepted
        # by the runtime's compressed-mesh decoder, so keep four local packed
        # vertices and remove them from this section's shared-local set.
        if sec["local_verts"] and len(packed_qverts) < min(4, len(sec["local_verts"])):
            for local_index in range(min(4, len(sec["local_verts"]))):
                key = tuple(sec["local_verts"][local_index][:3])
                if local_to_output.get(local_index) != len(sec["local_verts"]):
                    continue
                shared_keys.discard(key)
                local_to_output[local_index] = len(packed_qverts)
                packed_qverts.append(sec["qverts"][local_index])
        # Shared local indices begin immediately after the packed range.
        shared_values = []
        shared_cursor = 0
        for local_index, vertex in enumerate(sec["local_verts"]):
            key = tuple(vertex[:3])
            if key in shared_keys and local_to_output[local_index] == len(sec["local_verts"]):
                local_to_output[local_index] = len(packed_qverts) + shared_cursor
                shared_cursor += 1
                shared_values.append(shared_lookup[key])
        # Decoder semantics: firstSharedVertexIndex is the global index-array
        # slot corresponding to local index numPackedVertices.  The decoder
        # subtracts numPackedVertices from its base pointer, so this is the
        # array start before the section's shared-local entries.
        shared_start = len(all_shared_index) if shared_values else 0
        all_shared_index.extend(shared_values)
        sec["num_prims_out"] = len(sec["prims"])
        all_packed.extend(packed_qverts)
        for run in sec.get("material_runs") or [{"value": 0, "index": 0,
                                                   "count": len(sec["prims"])}]:
            if not (0 <= int(run["value"]) <= 0xFFFF and
                    0 <= int(run["index"]) <= 0xFF and
                    1 <= int(run["count"]) <= 0xFF and
                    int(run["index"]) + int(run["count"]) <= len(sec["prims"])):
                raise ValueError(f"invalid PrimitiveDataRun: {run}")
            all_runs.append(struct.pack("<HBB", int(run["value"]),
                                        int(run["index"]), int(run["count"])))
        sec["packed_qverts"] = packed_qverts
        sec["shared_start"] = shared_start
        sec["shared_count"] = len(shared_values)
        sec["shared_values"] = shared_values
        sec["local_to_output"] = local_to_output

    # Broadphase AABBs must describe the geometry the EDF6 decoder actually
    # reconstructs, not the pre-quantized source vertices.  Rebuild every
    # primitive bound from the exact on-wire binary32 codec/global bounds plus
    # the final packed/shared vertex streams.  Bounds are rounded outward by
    # one binary32 ULP only when nearest rounding would otherwise under-bound.
    wire_mn = tuple(_f32(v) for v in mn)
    wire_mx = tuple(_f32(v) for v in mx)
    shared_masks = ((1 << 21) - 1, (1 << 21) - 1, (1 << 22) - 1)

    def decode_shared(packed):
        qx = packed & shared_masks[0]
        qy = (packed >> 21) & shared_masks[1]
        qz = (packed >> 42) & shared_masks[2]
        qs = (qx, qy, qz)
        return tuple(wire_mn[i] + (wire_mx[i] - wire_mn[i]) *
                     qs[i] / shared_masks[i] for i in range(3))

    final_by_section = []
    for si, sec in enumerate(sections):
        a = sec["aabb"]
        codec = tuple(_f32(v) for v in
                      (a[0], a[1], a[2],
                       (a[3] - a[0]) / 2047.0,
                       (a[4] - a[1]) / 2047.0,
                       (a[5] - a[2]) / 1023.0))
        final_vertices = []
        vertex_ids = []
        for li,q in enumerate(sec["packed_qverts"]):
            final_vertices.append((codec[0] + codec[3] * (q & 2047),
                                   codec[1] + codec[4] * ((q >> 11) & 2047),
                                   codec[2] + codec[5] * ((q >> 22) & 1023)))
            vertex_ids.append((0,si,li))
        for shared_id in sec["shared_values"]:
            final_vertices.append(decode_shared(all_shared_vertices[shared_id]))
            vertex_ids.append((1,int(shared_id),0))
        rebuilt = []
        for prim in sec["prims"]:
            inds=(prim[0],prim[1],prim[2],prim[3])
            points = [final_vertices[sec["local_to_output"][inds[i]]] for i in range(4)]
            if inds[2] != inds[3]:
                # Runtime-accepted conservative flat-convex policy (Desert R10C):
                # the deterministic source-built baseline ordering is authoritative
                # for whether a quad may be represented as one flat-convex leaf.
                # Geometry may DISQUALIFY an existing baseline-flat quad, causing
                # flat -> split, but it must never synthesize a new flat leaf from
                # a baseline split quad.  The latter direction was isolated at
                # runtime as the cause of compressed-mesh invalid primitive/key
                # failures (R10/R10B), while flat -> split removed collision spikes.
                new_inds=_apply_runtime_safe_flat_policy(
                    inds,points,sec["local_to_output"].__getitem__,0.01)
                if new_inds != inds:
                    inds=new_inds
                    points=[final_vertices[sec["local_to_output"][inds[i]]] for i in range(4)]
                # If baseline-flat is false, the helper preserves the exact
                # baseline split record even when geometry alone looks flat.
            pa = _outward_aabb(points)
            rebuilt.append((inds[0],inds[1],inds[2],inds[3],pa,prim[5]))
        sec["prims"] = rebuilt
        # The section tree and its domain enclose the decoded geometry. The packed-vertex
        # codec keeps sec["aabb"].
        boxes = [prim[4] for prim in rebuilt]
        tree = refit_tree(sec["tree"], boxes)
        sec["domain"] = aabb_union(tree[0][0], tuple(
            _f32_outward(v, i < 3) for i, v in enumerate(a)))
        payload = encode_tree_nodes(tree, sec["domain"], four_byte=True)
        check_tree_nodes(payload, sec["domain"], boxes, four_byte=True)
        sec_tree_payloads.append(payload)
        final_by_section.append((final_vertices,vertex_ids))

    # Serialize primitive bytes only after final-geometry flat/split state has
    # been encoded into the equivalent four-index ordering.
    all_prims.clear()
    for sec in sections:
        for prim in sec["prims"]:
            la, lb, lc, ld = (sec["local_to_output"][prim[0]], sec["local_to_output"][prim[1]],
                              sec["local_to_output"][prim[2]], sec["local_to_output"][prim[3]])
            all_prims.append(bytes((la & 0xFF, lb & 0xFF, lc & 0xFF, ld & 0xFF)))

    # Runtime-accepted compatibility policy: leave triangleIsInterior zero.
    # R10A2 proved that enabling a conservative interior classifier did not
    # remove the remaining floor spikes, while R10C achieved near-ideal floor
    # collision with the flat->split policy alone and remained stable.  Keep
    # _build_interior_shape_keys above as a research/validation helper, but do
    # not activate it in the production compatibility path until a future map
    # demonstrates a concrete need.
    # bitfield_item was allocated zero-filled and intentionally stays zero.

    section_boxes = [sec["domain"] for sec in sections]
    p_payload = encode_tree_nodes(refit_tree(p_tree, section_boxes), wire_mn + wire_mx)
    check_tree_nodes(p_payload, wire_mn + wire_mx, section_boxes)
    parent_nodes_item = s.allocate_array("hkcdCompressedAabbCodecs::Aabb5BytesCodec",
                              len(p_tree), p_payload)

    sec_data = bytearray()
    for si, sec in enumerate(sections):
        rec = bytearray(96)
        struct.pack_into("<I", rec, 0, 0)
        struct.pack_into("<4f", rec, 16, *(sec["domain"][:3] + (0.0,)))
        struct.pack_into("<4f", rec, 32, *(sec["domain"][3:] + (0.0,)))
        codec = (sec["aabb"][0], sec["aabb"][1], sec["aabb"][2],
                 (sec["aabb"][3] - sec["aabb"][0]) / 2047.0,
                 (sec["aabb"][4] - sec["aabb"][1]) / 2047.0,
                 (sec["aabb"][5] - sec["aabb"][2]) / 1023.0)
        struct.pack_into("<6f", rec, 48, *codec)
        struct.pack_into("<I", rec, 72, sum(len(x["packed_qverts"]) for x in sections[:si]))
        struct.pack_into("<I", rec, 76, sec["shared_start"])
        # firstPrimitiveIndex is mesh-global, not section-local. Native EDF6
        # section arrays form a strict prefix sum over preceding primitive
        # counts: 0, n0, n0+n1, ... . Leaving this field zero makes every
        # non-first section address the wrong part of the primitives array.
        struct.pack_into("<I", rec, 80, sum(len(x["prims"]) for x in sections[:si]))
        sec_runs = sec.get("material_runs") or [{"value": 0, "index": 0, "count": len(sec["prims"])}]
        run_offset = sum(len(x.get("material_runs") or [{"value": 0, "index": 0, "count": len(x["prims"])}]) for x in sections[:si])
        struct.pack_into("<I", rec, 84, run_offset)
        rec[88] = len(sec["packed_qverts"])
        rec[89] = len(sec["prims"])
        rec[90] = len(sec_runs)
        rec[91] = 0
        struct.pack_into("<H", rec, 92, pleaf_map[si])
        sec_data += rec
    sections_item = s.allocate_array("hkcdStaticMeshTree::Section", num_sections, sec_data)

    prim_item = s.allocate_array("hkcdStaticMeshTree::Primitive", len(all_prims), b"".join(all_prims)) if all_prims else 0
    shared_index_item = (s.allocate_array("hkUint16", len(all_shared_index),
                               b"".join(struct.pack("<H", value) for value in all_shared_index))
                         if all_shared_index and "hkUint16" in s.types else 0)
    packed_item = s.allocate_array("unsigned int", len(all_packed), b"".join(struct.pack("<I", q) for q in all_packed)) if all_packed else 0
    shared_vertices_item = (s.allocate_array("unsigned long long", len(all_shared_vertices),
                                   b"".join(struct.pack("<Q", value) for value in all_shared_vertices))
                            if all_shared_vertices and "unsigned long long" in s.types else 0)
    run_item = s.allocate_array("hkcdDefaultStaticMeshTree::PrimitiveDataRun", len(all_runs), b"".join(all_runs)) if all_runs else 0

    md = bytearray(128)
    struct.pack_into("<I", md, 0, parent_nodes_item)
    simd_item = build_simd_tree(s, sections)
    if simd_item is not None:
        struct.pack_into("<I", md, 96, simd_item)
        struct.pack_into("<I", md, 100, 1)
        struct.pack_into("<I", md, 116, 1)
    struct.pack_into("<4f", md, 16, *(mn + (0.0,)))
    struct.pack_into("<4f", md, 32, *(mx + (0.0,)))
    struct.pack_into("<I", md, 48, num_tris)
    struct.pack_into("<I", md, 52, bits_per_key)
    struct.pack_into("<I", md, 56, max_key)
    md[60] = 0xFF
    struct.pack_into("<I", md, 64, sections_item)
    struct.pack_into("<I", md, 68, prim_item)
    struct.pack_into("<I", md, 72, shared_index_item)
    struct.pack_into("<I", md, 76, packed_item)
    struct.pack_into("<I", md, 80, shared_vertices_item)
    struct.pack_into("<I", md, 84, run_item)
    for si, payload in enumerate(sec_tree_payloads):
        tree_item = s.allocate_array("hkcdCompressedAabbCodecs::Aabb4BytesCodec",
                          len(payload) // 4, payload)
        s.overwrite(sections_item, si * 96, struct.pack("<I", tree_item))
    s.overwrite(md_item, 0, md)

    sh = bytearray(52)
    sh[0] = 8
    sh[1] = 3
    struct.pack_into("<H", sh, 2, 4)
    struct.pack_into("<I", sh, 4, bits_per_key)
    struct.pack_into("<f", sh, 8, 0.0)
    struct.pack_into("<I", sh, 24, 0xFFFFFFFF)
    struct.pack_into("<I", sh, 36, num_bits)
    struct.pack_into("<I", sh, 40, num_tris)
    struct.pack_into("<I", sh, 20, property_item)
    struct.pack_into("<I", sh, 28, md_item)
    struct.pack_into("<I", sh, 32, bitfield_item)
    s.overwrite(sh_item, 0, sh)
    return sh_item, md_item


