import { useRef } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Float, Sparkles } from '@react-three/drei'
import { useReducedMotion } from 'framer-motion'
import type { Group } from 'three'
import CanvasGuard from './CanvasGuard'

function Core() {
  const group = useRef<Group>(null)
  const reduced = useReducedMotion()
  useFrame((state, delta) => {
    if (!group.current || reduced) return
    group.current.rotation.y += delta * 0.12
    group.current.rotation.x += (state.pointer.y * 0.12 - group.current.rotation.x) * 0.025
    group.current.rotation.z += (state.pointer.x * 0.12 - group.current.rotation.z) * 0.025
  })
  return <>
    <ambientLight intensity={0.9} />
    <pointLight position={[3, 2, 3]} color="#9b72ff" intensity={30} />
    <pointLight position={[-3, -2, 1]} color="#35d7ff" intensity={22} />
    <Float speed={reduced ? 0 : 1.2} rotationIntensity={0.12} floatIntensity={0.3}>
      <group ref={group}>
        <mesh><icosahedronGeometry args={[1.12, 3]} /><meshPhysicalMaterial color="#17112e" emissive="#6529dc" emissiveIntensity={1.3} roughness={0.2} metalness={0.58} transmission={0.12} thickness={0.5} wireframe /></mesh>
        <mesh><icosahedronGeometry args={[0.72, 2]} /><meshPhysicalMaterial color="#18112d" emissive="#3bcfff" emissiveIntensity={0.38} roughness={0.24} metalness={0.65} transparent opacity={0.78} /></mesh>
        <mesh rotation={[0.5, 0.2, 0.1]}><torusGeometry args={[1.48, 0.009, 8, 128]} /><meshBasicMaterial color="#5de8ff" /></mesh>
        <mesh rotation={[1.1, 0.8, 0.9]}><torusGeometry args={[1.65, 0.007, 8, 128]} /><meshBasicMaterial color="#ae70ff" /></mesh>
      </group>
    </Float>
    <Sparkles count={32} scale={4.4} size={2.2} speed={0.18} color="#bfa5ff" />
  </>
}

export default function CoreVisual() {
  const reduced = useReducedMotion()
  if (reduced) return <div className="core-fallback" aria-label="Searchify AI core" />
  return <div className="core-canvas" aria-label="Animated Searchify AI core"><CanvasGuard fallback={<div className="core-fallback" aria-label="AI core visual unavailable" />}><Canvas camera={{ position: [0, 0, 5.2], fov: 43 }} dpr={[1, 1.5]} gl={{ alpha: true, antialias: true }}><Core /></Canvas></CanvasGuard></div>
}
