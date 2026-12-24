import { useRef } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Sparkles } from '@react-three/drei'
import { useReducedMotion } from 'framer-motion'
import type { Group, Mesh } from 'three'
import CanvasGuard from './CanvasGuard'

type CoreState = 'idle' | 'processing' | 'error'

function NeuralCore({ state }: { state: CoreState }) {
  const group = useRef<Group>(null)
  const shell = useRef<Mesh>(null)
  const reduced = useReducedMotion()
  const tint = state === 'error' ? '#ff7184' : state === 'processing' ? '#67eff0' : '#a87bff'
  useFrame((frame, delta) => {
    if (reduced) return
    if (group.current) {
      group.current.rotation.y += delta * (state === 'processing' ? 0.45 : 0.1)
      group.current.rotation.x += (frame.pointer.y * 0.22 - group.current.rotation.x) * 0.035
      group.current.rotation.z += (frame.pointer.x * 0.18 - group.current.rotation.z) * 0.035
    }
    if (shell.current) {
      const pulse = state === 'processing' ? 0.1 : 0.026
      const scale = 1 + Math.sin(frame.clock.elapsedTime * (state === 'processing' ? 3 : 1.15)) * pulse
      shell.current.scale.setScalar(scale)
    }
  })
  return <>
    <ambientLight intensity={0.8} />
    <pointLight position={[2.2, 2.4, 2.6]} color={tint} intensity={state === 'processing' ? 38 : 24} />
    <pointLight position={[-2, -1.8, 1]} color="#49dcfa" intensity={19} />
    <group ref={group}>
      <mesh ref={shell}><icosahedronGeometry args={[1.06, 3]} /><meshPhysicalMaterial color="#120e24" emissive={tint} emissiveIntensity={state === 'processing' ? 1.9 : 0.95} roughness={0.18} metalness={0.55} wireframe /></mesh>
      <mesh><icosahedronGeometry args={[0.68, 2]} /><meshPhysicalMaterial color="#17132d" emissive="#35d9f4" emissiveIntensity={0.46} roughness={0.25} metalness={0.66} transparent opacity={0.83} /></mesh>
      <mesh rotation={[0.6, 0.3, 0.1]}><torusGeometry args={[1.44, 0.012, 8, 128]} /><meshBasicMaterial color="#55e6fa" /></mesh>
      <mesh rotation={[1.1, 0.8, 0.9]}><torusGeometry args={[1.63, 0.009, 8, 128]} /><meshBasicMaterial color={tint} /></mesh>
      <mesh rotation={[0.2, 0.9, 0.5]}><torusGeometry args={[1.83, 0.006, 8, 128]} /><meshBasicMaterial color="#bd76ff" transparent opacity={0.62} /></mesh>
    </group>
    <Sparkles count={state === 'processing' ? 55 : 34} scale={4.5} size={2} speed={state === 'processing' ? 0.65 : 0.13} color={tint} />
  </>
}

export default function AICoreVisual({ state }: { state: CoreState }) {
  const reduced = useReducedMotion()
  if (reduced) return <div className={`ai-core-static ${state}`} aria-label={`AI core ${state}`} />
  return <div className={`ai-core-canvas ${state}`} aria-label={`Interactive Searchify AI core, ${state}`}><CanvasGuard fallback={<div className="ai-core-fallback" aria-label="AI core visual unavailable" />}><Canvas camera={{ position: [0, 0, 5.2], fov: 42 }} dpr={[1, 1.25]} gl={{ alpha: true, antialias: true }}><NeuralCore state={state} /></Canvas></CanvasGuard></div>
}
