// Picks a still or the canvas. With motion on, the stage stays empty until the first input.
// That input shows the start still and loads the scene code, so text renders first.
import { type ComponentProps, useCallback, useEffect, useRef, useState } from 'react'
import './HeroScene.css'

type Scene = typeof import('../../scenes/SceneA').default
type SceneState = Parameters<ComponentProps<Scene>['onStateChange']>[0]

const FIRST_INPUT_EVENTS = ['scroll', 'touchstart', 'pointermove', 'keydown']
const TEXT_ALTERNATIVE =
  'Illustration: many duplicate data points collapse into a few clean ones. Below them, 13 blocks lock into one line. One block has the accent colour. It marks the single hotfix.'

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)'

// False without WebGL 2, which three.js needs.
function hasWebglSupport() {
  const context = document.createElement('canvas').getContext('webgl2')
  context?.getExtension('WEBGL_lose_context')?.loseContext()
  return context !== null
}

function useSceneOnFirstInput(isEnabled: boolean, onFail: () => void) {
  const [hasInput, setHasInput] = useState(false)
  const [loadedScene, setLoadedScene] = useState<{ SceneA: Scene } | null>(null)

  // True after the scene was off. Only a settings change turns it on again, and that counts as the first input.
  const hasBeenDisabled = useRef(false)

  useEffect(() => {
    if (!isEnabled) {
      hasBeenDisabled.current = true
      return
    }
    const loadSceneAsync = async () => {
      try {
        const sceneModule = await import('../../scenes/SceneA')
        setLoadedScene({ SceneA: sceneModule.default })
      } catch {
        onFail()
      }
    }
    const removeInputListeners = () => {
      FIRST_INPUT_EVENTS.forEach((eventName) => window.removeEventListener(eventName, handleFirstInput))
    }
    function handleFirstInput() {
      removeInputListeners()
      setHasInput(true)
      void loadSceneAsync()
    }
    FIRST_INPUT_EVENTS.forEach((eventName) => window.addEventListener(eventName, handleFirstInput, { passive: true }))
    // A reload can restore the scroll position before this listener exists.
    if (window.scrollY > 0 || hasBeenDisabled.current) handleFirstInput()
    return removeInputListeners
  }, [isEnabled, onFail])

  return { hasInput, SceneA: loadedScene?.SceneA }
}

// True with reduced motion or without WebGL. Follows the setting after load, and each change calls onChange.
function useIsMotionBlocked(onChange: () => void) {
  const [hasWebgl] = useState(hasWebglSupport)
  const [isReducedMotion, setIsReducedMotion] = useState(() => window.matchMedia(REDUCED_MOTION_QUERY).matches)

  useEffect(() => {
    const query = window.matchMedia(REDUCED_MOTION_QUERY)
    const handleChange = () => {
      setIsReducedMotion(query.matches)
      onChange()
    }
    query.addEventListener('change', handleChange)
    return () => query.removeEventListener('change', handleChange)
  }, [onChange])

  return isReducedMotion || !hasWebgl
}

// The stills have alt="", because the text alternative is always next to them.
function StillImage({ isSettled }: { isSettled: boolean }) {
  if (isSettled) return <img src="/stills/hero-still.webp" alt="" decoding="async" width={1600} height={900} />
  return (
    <picture>
      <source media="(max-width: 639.98px)" srcSet="/stills/hero-start-small.webp" />
      <img src="/stills/hero-start.webp" alt="" width={1600} height={900} decoding="async" />
    </picture>
  )
}

export default function HeroScene() {
  const sectionRef = useRef<HTMLElement>(null)
  const [hasFailed, setHasFailed] = useState(false)
  const [sceneState, setSceneState] = useState<SceneState | null>(null)
  // A new canvas starts from the start state, so the old state is dropped.
  const resetSceneState = useCallback(() => setSceneState(null), [])
  const isMotionBlocked = useIsMotionBlocked(resetSceneState)
  const isStill = isMotionBlocked || hasFailed
  const handleFail = useCallback(() => setHasFailed(true), [])
  const { hasInput, SceneA } = useSceneOnFirstInput(!isStill, handleFail)

  // 0 until the section reaches the top of the window. 1 when its bottom reaches the bottom.
  const readScrollShare = useCallback(() => {
    const box = sectionRef.current?.getBoundingClientRect()
    if (!box || box.height <= window.innerHeight) return 1
    return Math.min(1, Math.max(0, -box.top / (box.height - window.innerHeight)))
  }, [])

  return (
    <section
      ref={sectionRef}
      className={isStill ? 'hero-scene' : 'hero-scene hero-scene-motion'}
      data-scene={isStill ? 'still' : (sceneState ?? 'start')}
    >
      <div className="hero-stage">
        {/* The start still stays until the canvas reports its first frame. */}
        {(isStill || (hasInput && !sceneState)) && <StillImage isSettled={isStill} />}
        {!isStill && SceneA && (
          <div className="hero-canvas">
            <SceneA onStateChange={setSceneState} onFail={handleFail} readScrollShare={readScrollShare} />
          </div>
        )}
      </div>
      <p className="visually-hidden">{TEXT_ALTERNATIVE}</p>
    </section>
  )
}
