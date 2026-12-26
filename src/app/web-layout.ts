/** A line between two things, stronger the more alike they are. */
export interface Thread {
  a: string;
  b: string;
  alike: number;
}

/** Positions run from -1 to 1 in both directions, with 0, 0 in the middle. */
export interface Spot {
  id: string;
  x: number;
  y: number;
}

export interface WebLayout {
  spots: Spot[];
  rings: number;
}

const RING = 6; // the first ring holds 6, the second 12, the third 18

/**
 * Lays things out like a spider web. The one most like all the others sits in the middle, and
 * the rest are placed ring by ring, each as near as possible to whatever it's most like.
 */
export function layOut(ids: string[], threads: Thread[]): WebLayout {
  if (ids.length < 3) {
    return { spots: ids.map((id, i) => ({ id, x: ids.length === 1 ? 0 : i * 1.2 - 0.6, y: 0 })), rings: 1 };
  }
  const near = new Map<string, Map<string, number>>(ids.map((id) => [id, new Map()]));
  for (const { a, b, alike } of threads) {
    near.get(a)?.set(b, alike);
    near.get(b)?.set(a, alike);
  }
  const pull = (id: string): number => [...near.get(id)!.values()].reduce((sum, alike) => sum + alike, 0);
  const middle = ids.reduce((best, id) => (pull(id) > pull(best) ? id : best));

  let rings = 1;
  while (3 * rings * (rings + 1) < ids.length - 1) {
    rings++;
  }
  const angles = new Map<string, number>([[middle, 0]]);
  const spots: Spot[] = [{ id: middle, x: 0, y: 0 }];
  const waiting = new Set(ids.filter((id) => id !== middle));

  for (let ring = 1; ring <= rings; ring++) {
    const size = Math.min(ring * RING, waiting.size);
    const free = Array.from({ length: size }, (_, i) => ((i + (ring % 2) / 2) / size) * 2 * Math.PI);
    while (free.length) {
      // Next comes whatever has the strongest thread to something already in the web.
      let next = '';
      let anchor = middle;
      let best = -Infinity;
      for (const id of waiting) {
        for (const [other, alike] of near.get(id)!) {
          if (angles.has(other) && alike > best) {
            [next, anchor, best] = [id, other, alike];
          }
        }
      }
      next ||= waiting.values().next().value!;
      const target = angles.get(anchor)!;
      const slot = free.reduce((a, b, i) => (apart(b, target) < apart(free[a], target) ? i : a), 0);
      const [angle] = free.splice(slot, 1);
      waiting.delete(next);
      angles.set(next, angle);
      spots.push({ id: next, x: (Math.sin(angle) * ring) / rings, y: (-Math.cos(angle) * ring) / rings });
    }
  }
  return { spots, rings };
}

function apart(a: number, b: number): number {
  const gap = Math.abs(a - b) % (2 * Math.PI);
  return Math.min(gap, 2 * Math.PI - gap);
}

/** How strong each thread looks, from 0 to 1, compared with the others in the same web. */
export function strengths(threads: Thread[]): number[] {
  const values = threads.map((thread) => thread.alike);
  const low = Math.min(...values);
  const span = Math.max(...values) - low;
  return values.map((value) => (span > 1e-6 ? (value - low) / span : 0.6));
}
