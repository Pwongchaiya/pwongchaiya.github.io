// Scene A: duplicate points collapse to 10, then 13 blocks lock into one line.
import { Canvas, type GLProps, useFrame, useThree } from '@react-three/fiber'
import { useEffect, useMemo, useRef, useState } from 'react'
import { type Group, type InstancedMesh, Object3D, WebGLRenderer } from 'three'
import { BLOCK_COUNT, createBlockLayout, createPointLayout } from './sceneLayout'
import { createSceneTimeline, type SceneState, type SceneTimeline } from './sceneTimeline'

type SceneAProps = {
  onStateChange: (sceneState: SceneState) => void
  onFail: () => void
  readScrollShare: () => number
}

const SMALL_SCREEN_QUERY = '(max-width: 639.98px)'
const PULSE_GROWTH = 0.25

// Colours and timing come from src/tokens.css only.
function readSceneTokens() {
  const styles = getComputedStyle(document.documentElement)
  const readToken = (name: string) => styles.getPropertyValue(name).trim()
  const duration = readToken('--dur')
  return {
    textColour: readToken('--text'),
    accentColour: readToken('--accent'),
    easing: readToken('--ease'),
    durationMs: parseFloat(duration) * (duration.endsWith('ms') ? 1 : 1000),
  }
}

// Starts the due moves, reports the state and asks for frames while a move runs.
function SceneDirector({ timeline, onStateChange, readScrollShare }: Omit<SceneAProps, 'onFail'> & { timeline: SceneTimeline }) {
  const invalidate = useThree((three) => three.invalidate)
  const frameCount = useRef(0)
  const reportedState = useRef<SceneState | null>(null)

  useEffect(() => {
    const handleScroll = () => invalidate()
    window.addEventListener('scroll', handleScroll, { passive: true })
    window.addEventListener('resize', handleScroll)
    return () => {
      window.removeEventListener('scroll', handleScroll)
      window.removeEventListener('resize', handleScroll)
    }
  }, [invalidate])

  useFrame(() => {
    frameCount.current += 1
    // The first frame draws the start state. Moves begin after it is on screen.
    if (frameCount.current === 1) {
      invalidate()
      return
    }
    timeline.startDueMoves(readScrollShare())
    const sceneState = timeline.readState()
    if (sceneState !== reportedState.current) {
      reportedState.current = sceneState
      onStateChange(sceneState)
    }
    if (timeline.isRunning()) invalidate()
  })
  return null
}

function DataPoints({ timeline, colour }: { timeline: SceneTimeline; colour: string }) {
  const meshRef = useRef<InstancedMesh>(null)
  const [pointCount] = useState(() => (window.matchMedia(SMALL_SCREEN_QUERY).matches ? 120 : 250))
  const points = useMemo(() => createPointLayout(pointCount), [pointCount])
  const matrixHolder = useMemo(() => new Object3D(), [])

  useFrame(() => {
    const mesh = meshRef.current
    if (!mesh) return
    points.forEach(({ clusterIndex, settled, offset }, i) => {
      const remaining = 1 - timeline.readCluster(clusterIndex)
      matrixHolder.position.set(settled.x + offset.x * remaining, settled.y + offset.y * remaining, offset.z * remaining)
      matrixHolder.updateMatrix()
      mesh.setMatrixAt(i, matrixHolder.matrix)
    })
    mesh.instanceMatrix.needsUpdate = true
  })

  return (
    <instancedMesh ref={meshRef} args={[undefined, undefined, pointCount]} frustumCulled={false}>
      <sphereGeometry args={[0.11, 12, 8]} />
      <meshLambertMaterial color={colour} />
    </instancedMesh>
  )
}

// The last block is the hotfix block. Its accent colour is the only difference, and it pulses once.
function Blocks({ timeline, colours }: { timeline: SceneTimeline; colours: { textColour: string; accentColour: string } }) {
  const groupRef = useRef<Group>(null)
  const blocks = useMemo(() => createBlockLayout(), [])

  useFrame(() => {
    groupRef.current?.children.forEach((mesh, i) => {
      const { settled, offset } = blocks[i]
      const remaining = 1 - timeline.readBlock(i)
      mesh.position.set(settled.x + offset.x * remaining, settled.y + offset.y * remaining, 0)
      mesh.rotation.z = offset.angle * remaining
      if (i === BLOCK_COUNT - 1) mesh.scale.setScalar(1 + PULSE_GROWTH * timeline.readPulse())
    })
  })

  return (
    <group ref={groupRef}>
      {blocks.map(({ settled }, i) => (
        <mesh key={settled.x}>
          <boxGeometry args={[0.9, 0.9, 0.5]} />
          <meshLambertMaterial color={i === BLOCK_COUNT - 1 ? colours.accentColour : colours.textColour} />
        </mesh>
      ))}
    </group>
  )
}

// A faint grid behind everything. It never moves.
function BackgroundGrid({ colour }: { colour: string }) {
  const linePositions = useMemo(() => {
    const columns = [...Array(21).keys()].map((i) => [i - 10, -7, 0, i - 10, 7, 0])
    const rows = [...Array(15).keys()].map((i) => [-10, i - 7, 0, 10, i - 7, 0])
    return new Float32Array([...columns, ...rows].flat())
  }, [])
  return (
    <lineSegments position={[0, 0, -1.2]}>
      <bufferGeometry>
        <bufferAttribute attach="attributes-position" args={[linePositions, 3]} />
      </bufferGeometry>
      <lineBasicMaterial color={colour} transparent opacity={0.07} />
    </lineSegments>
  )
}

export default function SceneA({ onStateChange, onFail, readScrollShare }: SceneAProps) {
  const [tokens] = useState(readSceneTokens)
  const [timeline] = useState(() => createSceneTimeline(tokens.durationMs, tokens.easing))
  const [canvas, setCanvas] = useState<HTMLCanvasElement | null>(null)

  // A lost WebGL context leaves an empty canvas, so the page shows the settled still.
  useEffect(() => {
    canvas?.addEventListener('webglcontextlost', onFail)
    return () => canvas?.removeEventListener('webglcontextlost', onFail)
  }, [canvas, onFail])

  // Canvas rethrows a renderer error during render, which removes the page. So the error stops here.
  // The promise then stays open, and Canvas waits until the still replaces it.
  const createRendererAsync: GLProps = async (defaultProps) => {
    try {
      return new WebGLRenderer(defaultProps)
    } catch {
      onFail()
      return new Promise<never>(() => {})
    }
  }

  return (
    <Canvas
      gl={createRendererAsync}
      flat
      frameloop="demand"
      dpr={[1, 4]}
      camera={{ position: [0, 3.5, 16.4], fov: 30 }}
      resize={{ scroll: false }}
      onCreated={({ gl }) => {
        gl.domElement.setAttribute('aria-hidden', 'true')
        setCanvas(gl.domElement)
      }}
    >
      <ambientLight color={tokens.textColour} intensity={2} />
      <directionalLight color={tokens.textColour} intensity={1.6} position={[-3, 5, 8]} />
      <SceneDirector timeline={timeline} onStateChange={onStateChange} readScrollShare={readScrollShare} />
      <BackgroundGrid colour={tokens.textColour} />
      <DataPoints timeline={timeline} colour={tokens.textColour} />
      <Blocks timeline={timeline} colours={tokens} />
    </Canvas>
  )
}
