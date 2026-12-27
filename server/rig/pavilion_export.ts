// Run from Thread's app/ (rummand/thread): npx vite-node <this file> <mux>/server/rig/fixtures/pavilion.json
// Writes Thread's pavilion (PAVILION.md, pavilion.ts) as plain meshes for pavilion_scene.py. Thread code, our geometry.
// Thread's pavilion as plain meshes (house frame, Thread's axes: y up, the long glass faces -z), for mux's Blender.
import { writeFileSync } from 'node:fs';
import { modernHouse } from '/home/user/thread/app/src/sets/gen/houseSheet.ts';
import { buildHouse } from '/home/user/thread/app/src/sets/gen/houses.ts';
import { buildBox } from '/home/user/thread/app/src/sets/gen/box.ts';
import { buildPiece, kitPiece } from '/home/user/thread/app/src/sets/kit/index.ts';
import { BUILT, CURTAIN_HEIGHT, CURTAINS, FURNITURE, HOUSE_SLOTS, LINEN, LONG_GLASS_PANES } from '/home/user/thread/app/scripts/homepage-journey/pavilion.ts';

const out: any[] = [];
const push = (name: string, m: any, slotName: (s: any) => string, mats: Record<string, any>, at: number[], yaw = 0, scale = [1, 1, 1]) => {
  const c = Math.cos((yaw * Math.PI) / 180), s = Math.sin((yaw * Math.PI) / 180);
  const P = m.positions as Float32Array;
  const pos: number[] = [];
  for (let i = 0; i < P.length; i += 3) {
    const x = P[i] * scale[0], y = P[i + 1] * scale[1], z = P[i + 2] * scale[2];
    // three.js rotation about +y: x' = x cos + z sin, z' = -x sin + z cos
    pos.push(+(at[0] + x * c + z * s).toFixed(5), +(at[1] + y).toFixed(5), +(at[2] - x * s + z * c).toFixed(5));
  }
  const groups = m.groups.map((g: any) => {
    const sn = slotName(g.slot);
    return { slot: sn, mat: mats[sn] ?? null, tris: Array.from(m.indices.subarray(g.start, g.start + g.count)) };
  });
  out.push({ name, pos, uv: Array.from(m.uvs as Float32Array).map((v) => +v.toFixed(4)), groups });
};
const params = modernHouse({ length: 12 });
(params.walls[2].openings[0] as any).panes = LONG_GLASS_PANES;
const house = buildHouse(params, 1, {}, 3);
const F = params.floor;
push('House', house, (s) => String(s), HOUSE_SLOTS, [0, 0, 0]);
for (const p of FURNITURE) {
  const m = buildPiece(p.kit as any);
  const row = kitPiece(p.kit as any)!;
  if (!m) throw new Error(p.kit);
  const mats: Record<string, any> = {};
  for (const w of row.slots) mats[w] = p.slots?.[w] ?? p.mat ?? null;
  push(`${p.kit}`, m, (i) => row.slots[i as number], mats, [p.x, F + (p.y ?? 0), p.z], p.yaw ?? 0, p.scale ?? [1, 1, 1]);
}
for (const b of BUILT) push(b.id, buildBox({ size: b.size, shape: b.shape } as any), () => 'box', { box: b.mat }, [b.x, F + b.y, b.z]);
CURTAINS.forEach((c, i) => push(`curtain${i + 1}`, buildBox({ size: [c.w, CURTAIN_HEIGHT, c.d], shape: 'cylinder' } as any), () => 'box', { box: LINEN }, [c.x, F, c.z]));
const lay = (house as any).meta;
writeFileSync(process.argv[2], JSON.stringify({ frame: 'thread house frame, y up, metres; Blender = (x, -z, y)', floor: F, params, meta: lay, parts: out }));
console.log('parts', out.length, 'house verts', house.positions.length / 3, 'slots', house.groups.map((g: any) => g.slot).join(','));
