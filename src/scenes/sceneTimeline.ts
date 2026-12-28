// Scroll starts each move. Web Animations gives the time and the curve, so no move runs backwards.
import { BLOCK_COUNT, CLUSTER_COUNT } from './sceneLayout'

export type SceneState = 'start' | 'moving' | 'settled'
export type SceneTimeline = ReturnType<typeof createSceneTimeline>

type Move = Animation | null

// Start points as a share of the scroll through the scene.
const CLUSTER_SCROLL = { first: 0.05, last: 0.45 }
const BLOCK_SCROLL = { first: 0.5, last: 0.9 }

function startMove(timing: KeyframeEffectOptions): Animation {
  const move = new Animation(new KeyframeEffect(null, null, { ...timing, fill: 'both' }), document.timeline)
  move.play()
  return move
}

function readMove(move: Move | undefined): number {
  return move?.effect?.getComputedTiming().progress ?? 0
}

// True when the scroll passed the start point of move `index`. Start points are spread evenly.
function isDue(scrollShare: number, { first, last }: typeof CLUSTER_SCROLL, position: number) {
  return scrollShare >= first + position * (last - first)
}

export function createSceneTimeline(durationMs: number, easing: string) {
  const clusterMoves: Move[] = Array<Move>(CLUSTER_COUNT).fill(null)
  const blockMoves: Move[] = Array<Move>(BLOCK_COUNT).fill(null)
  // The hotfix pulse: one move up, then one move down. Both wait for the last lock to end.
  let pulseMoves: Animation[] = []
  // Block starts are a queue: each starts at least a quarter of the duration after the one before.
  let nextBlockStartMs = 0
  const listMoves = () => [...clusterMoves, ...blockMoves, ...pulseMoves]
  const isRunning = () => listMoves().some((move) => move !== null && move.playState !== 'finished')

  return {
    isRunning,
    startDueMoves(scrollShare: number) {
      clusterMoves.forEach((move, i) => {
        if (move || !isDue(scrollShare, CLUSTER_SCROLL, i / (CLUSTER_COUNT - 1))) return
        clusterMoves[i] = startMove({ duration: 3 * durationMs, easing })
      })
      blockMoves.forEach((move, i) => {
        if (move || !isDue(scrollShare, BLOCK_SCROLL, i / (BLOCK_COUNT - 1))) return
        const nowMs = Number(document.timeline.currentTime ?? 0)
        const startMs = Math.max(nowMs, nextBlockStartMs)
        nextBlockStartMs = startMs + durationMs / 4
        const delay = startMs - nowMs
        blockMoves[i] = startMove({ delay, duration: durationMs, easing })
        if (i !== BLOCK_COUNT - 1) return
        // The last block has the longest delay, so the pulse waits for the whole queue.
        pulseMoves = [1, 2].map((step) => startMove({ delay: delay + step * durationMs, duration: durationMs, easing }))
      })
    },
    readCluster: (clusterIndex: number) => readMove(clusterMoves[clusterIndex]),
    readBlock: (blockIndex: number) => readMove(blockMoves[blockIndex]),
    readPulse: () => readMove(pulseMoves[0]) - readMove(pulseMoves[1]),
    readState(): SceneState {
      const moves = listMoves()
      if (moves.every((move) => move === null)) return 'start'
      return moves.every((move) => move !== null) && !isRunning() ? 'settled' : 'moving'
    },
  }
}
