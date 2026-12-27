// Fixed positions for Scene A. A fixed seed makes the stills and the canvas match.
const SEED = 38
const BLOCK_PITCH = 1.12
const BLOCK_LINE_Y = -2.8
// Ten uneven cluster centres, left to right, in the upper two thirds of the view.
const CLUSTER_CENTRES = [
  [-6.5, 2.3], [-5.1, 0.5], [-3.7, 2.9], [-2.2, 1.2], [-0.8, 2.5],
  [0.7, 0.4], [2.1, 2.8], [3.6, 1.1], [5.0, 2.4], [6.4, 0.8],
]

export const BLOCK_COUNT = 13
export const CLUSTER_COUNT = CLUSTER_CENTRES.length

// The mulberry32 generator: the same seed gives the same numbers from 0 to 1.
function createSeededRandom(seed: number) {
  let state = seed
  return () => {
    state = (state + 0x6d2b79f5) | 0
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state)
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 2 ** 32
  }
}

// Each point starts around its cluster centre and ends on it. Cluster sizes are uneven.
export function createPointLayout(pointCount: number) {
  const random = createSeededRandom(SEED)
  const spreads = CLUSTER_CENTRES.map(() => 0.65 + random() * 0.4)
  return [...Array(pointCount).keys()].map((i) => {
    const clusterIndex = i < CLUSTER_COUNT ? i : Math.floor(random() * CLUSTER_COUNT)
    const [x, y] = CLUSTER_CENTRES[clusterIndex]
    const angle = random() * Math.PI * 2
    const radius = spreads[clusterIndex] * Math.sqrt(random())
    return {
      clusterIndex,
      settled: { x, y },
      offset: { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius, z: (random() - 0.5) * 0.8 },
    }
  })
}

// Each block ends in one line. Before the lock it sits above or below the line, at an angle.
export function createBlockLayout() {
  const random = createSeededRandom(SEED + 1)
  return [...Array(BLOCK_COUNT).keys()].map((i) => {
    const side = random() < 0.5 ? -1 : 1
    const tilt = random() < 0.5 ? -1 : 1
    return {
      settled: { x: (i - (BLOCK_COUNT - 1) / 2) * BLOCK_PITCH, y: BLOCK_LINE_Y },
      offset: { x: (random() - 0.5) * 0.3, y: side * (0.35 + random() * 0.55), angle: tilt * (0.2 + random() * 0.4) },
    }
  })
}
