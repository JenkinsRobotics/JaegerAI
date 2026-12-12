import { useStore } from '@nanostores/react'
import { useEffect, useRef } from 'react'

import { $onBattery } from '@/store/power'

type Scene = { lifetime: number; motion: boolean; busy: boolean; lowPower?: boolean }

// The volume below a horizontal cut grows faster than its height in a square pyramid.
export function sandHeight(seconds: number) {
  const year = 365.25 * 86400
  return 1 - Math.cbrt(year / (year + Math.max(0, seconds)))
}

function drawPyramid(ctx: CanvasRenderingContext2D, height: number, busy: boolean) {
  const ink = busy ? '#b7ecfa' : '#f4ce8d'
  ctx.clearRect(0, 0, 240, 160)
  ctx.lineWidth = 0.7
  const line = (x: number, y: number, a: number, b: number, opacity: number) => {
    ctx.globalAlpha = opacity
    ctx.beginPath()
    ctx.moveTo(x, y)
    ctx.lineTo(a, b)
    ctx.stroke()
  }
  ctx.strokeStyle = '#94adc9'
  for (const radius of [93, 106]) {
    ctx.globalAlpha = 0.27
    ctx.beginPath()
    ctx.ellipse(120, 117, radius, radius * 0.28, 0, 0, 2 * Math.PI)
    ctx.stroke()
  }
  const base = [[37, 113], [140, 93], [203, 120], [100, 144]]
  for (let i = 0; i < base.length; i++) {
    const [x, y] = base[i]
    const [a, b] = base[(i + 1) % 4]
    for (let j = 1; j <= 9; j++) {
      const f = j / 9
      line(120 + f * (x - 120), 16 + f * (y - 16), 120 + f * (a - 120), 16 + f * (b - 16),
        j === 9 ? 0.8 : i < 2 ? 0.12 : 0.3)
      line(120, 16, x + f * (a - x), y + f * (b - y), j === 9 ? 0.96 : 0.15)
    }
  }
  ctx.fillStyle = ink
  ctx.globalAlpha = 0.43
  ctx.beginPath()
  for (const [x, y] of base) ctx.lineTo(x + height * (120 - x), y + height * (16 - y))
  ctx.closePath()
  ctx.fill()
  const floor = 117 - height * 101
  const light = ctx.createRadialGradient(120, floor, 0, 120, floor, 37)
  light.addColorStop(0, ink)
  light.addColorStop(1, 'transparent')
  ctx.fillStyle = light
  ctx.fillRect(83, floor - 37, 74, 74)
  ctx.globalAlpha = 1
}

function drawGrains(ctx: CanvasRenderingContext2D, height: number, phase: number, busy: boolean) {
  const floor = 117 - height * 101
  ctx.fillStyle = busy ? '#b7ecfa' : '#f4ce8d'
  for (let i = 0; i < 50; i++) {
    const t = (i * 0.618 + phase * (0.37 + (i % 5) * 0.024)) % 1
    const x = 120 + Math.sin(i * 2.3 + t * 4) * (1 + 5 * t)
    ctx.globalAlpha = 1 - t * 0.57
    ctx.fillRect(x, 16 + t * t * (floor - 16), 1.25, 1.8)
  }
  ctx.globalAlpha = 1
  ctx.fillRect(118.5, 14.5, 3, 3)
}

export function Sands({ lifetime, motion, busy, lowPower = false }: Scene) {
  const ref = useRef<HTMLCanvasElement>(null)
  const onBattery = useStore($onBattery)
  useEffect(() => {
    const canvas = ref.current
    const ctx = canvas?.getContext('2d')
    if (!canvas || !ctx) return
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)')
    const start = performance.now()
    let timer: number | undefined
    let visible = false
    let stopped = false
    // Only the narrow column of falling grains changes between Gateway snapshots.
    const strip = document.createElement('canvas')
    strip.width = 40
    strip.height = 240
    const backing = strip.getContext('2d')
    let height = -1
    ctx.setTransform(2, 0, 0, 2, 0, 0)
    function render() {
      window.clearTimeout(timer)
      const budget = document.documentElement.dataset.jaegerSceneBudget
      if (stopped || !visible || document.hidden || budget === 'hidden' || !ctx || !canvas) return
      const fps = lowPower || onBattery || budget === 'low-power' ? 4 : busy ? 15 : 8
      const seconds = performance.now() / 1000
      const animate = motion && !reduce.matches
      const next = sandHeight(lifetime + seconds - start / 1000)
      if (!backing || Math.abs(next - height) > 0.001) {
        height = next
        drawPyramid(ctx, height, busy)
        backing?.clearRect(0, 0, 40, 240)
        backing?.drawImage(canvas, 220, 0, 40, 240, 0, 0, 40, 240)
      } else {
        ctx.clearRect(110, 0, 20, 120)
        ctx.drawImage(strip, 110, 0, 20, 120)
      }
      drawGrains(ctx, height, animate ? seconds : 0, busy)
      if (animate) timer = window.setTimeout(render, 1000 / fps)
    }
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting
      render()
    })
    observer.observe(canvas)
    reduce.addEventListener('change', render)
    document.addEventListener('visibilitychange', render)
    window.addEventListener('jaeger:scene-budget', render)
    return () => {
      stopped = true
      window.clearTimeout(timer)
      observer.disconnect()
      reduce.removeEventListener('change', render)
      document.removeEventListener('visibilitychange', render)
      window.removeEventListener('jaeger:scene-budget', render)
    }
  }, [lifetime, motion, busy, lowPower, onBattery])
  return <canvas aria-hidden height={320} ref={ref} width={480} />
}
