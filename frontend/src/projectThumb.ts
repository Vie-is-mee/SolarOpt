import type {Config, Design, Obstacle, Point} from './studioTypes'
import type {FrameRef} from './editor/geo'
import {sameFrame} from './editor/geo'
import {footprint, outerRoof} from './editorGeometry'
import {panelCorners} from './layoutMeasurements'

export const THUMB_WIDTH = 480
export const THUMB_HEIGHT = 300
export const THUMB_MARGIN = 0.12
export const MAX_THUMB_BYTES = 60_000

export type ThumbGround = {frame: FrameRef; url: string}
export type ThumbInput = {
  config: Config
  design?: Design | null
  obstacles?: Obstacle[]
  ground?: ThumbGround | null
}
export type ThumbViewport = {
  width: number
  height: number
  minX: number
  maxX: number
  minY: number
  maxY: number
  scale: number
  offsetX: number
  offsetY: number
}

/** Pure viewport calculation: fits the roof inside width × height leaving a 12% margin on every side. */
export function computeThumbViewport(
  config: Pick<Config, 'roof_width_m' | 'roof_height_m' | 'roof_polygon' | 'roof_faces'>,
  width = THUMB_WIDTH,
  height = THUMB_HEIGHT,
  margin = THUMB_MARGIN,
): ThumbViewport {
  const safeW = Number.isFinite(width) && width > 0 ? width : THUMB_WIDTH
  const safeH = Number.isFinite(height) && height > 0 ? height : THUMB_HEIGHT
  const safeM = Number.isFinite(margin) ? Math.max(0, Math.min(0.45, margin)) : THUMB_MARGIN

  const rawPts: Point[] =
    config.roof_polygon.length >= 3
      ? config.roof_polygon
      : config.roof_faces && config.roof_faces.length > 0
        ? config.roof_faces.flatMap(f => f.polygon)
        : outerRoof(config as Config)

  const pts = rawPts.filter(p => Number.isFinite(p.x) && Number.isFinite(p.y))
  const fallbackW = Number.isFinite(config.roof_width_m) && config.roof_width_m > 0 ? config.roof_width_m : 1
  const fallbackH = Number.isFinite(config.roof_height_m) && config.roof_height_m > 0 ? config.roof_height_m : 1
  const box = pts.length >= 3 ? pts : [{x: 0, y: 0}, {x: fallbackW, y: 0}, {x: fallbackW, y: fallbackH}, {x: 0, y: fallbackH}]

  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity
  for (const p of box) {
    if (p.x < minX) minX = p.x
    if (p.x > maxX) maxX = p.x
    if (p.y < minY) minY = p.y
    if (p.y > maxY) maxY = p.y
  }
  const spanX = Math.max(0.1, maxX - minX)
  const spanY = Math.max(0.1, maxY - minY)
  const usableW = Math.max(1, safeW * (1 - 2 * safeM))
  const usableH = Math.max(1, safeH * (1 - 2 * safeM))
  const scale = Math.min(usableW / spanX, usableH / spanY)
  const cx = (minX + maxX) / 2
  const cy = (minY + maxY) / 2
  return {
    width: safeW,
    height: safeH,
    minX,
    maxX,
    minY,
    maxY,
    scale,
    offsetX: safeW / 2 - cx * scale,
    offsetY: safeH / 2 + cy * scale,
  }
}

/** Converts drawing coordinates (+X right, +Y up) to canvas pixels (+X right, +Y down). */
export function projectToThumb(vp: ThumbViewport, p: Point): Point {
  return {x: vp.offsetX + p.x * vp.scale, y: vp.offsetY - p.y * vp.scale}
}

function tracePoly(ctx: CanvasRenderingContext2D, vp: ThumbViewport, pts: Point[]): boolean {
  if (pts.length < 3) return false
  const first = projectToThumb(vp, pts[0])
  ctx.beginPath()
  ctx.moveTo(first.x, first.y)
  for (let i = 1; i < pts.length; i++) {
    const pt = projectToThumb(vp, pts[i])
    ctx.lineTo(pt.x, pt.y)
  }
  ctx.closePath()
  return true
}

function loadImage(url: string): Promise<HTMLImageElement | null> {
  return new Promise(resolve => {
    if (typeof Image === 'undefined') {
      resolve(null)
      return
    }
    const img = new Image()
    if (!url.startsWith('data:') && !url.startsWith('blob:')) img.crossOrigin = 'anonymous'
    img.onload = () => resolve(img)
    img.onerror = () => resolve(null)
    img.src = url
  })
}

function encodeWebp(canvas: HTMLCanvasElement): string | null {
  const qualities = [0.86, 0.74, 0.62, 0.5, 0.38, 0.28, 0.2]
  for (const q of qualities) {
    const url = canvas.toDataURL('image/webp', q)
    if (url.startsWith('data:image/webp') && url.length <= MAX_THUMB_BYTES) return url
  }
  for (const q of [0.78, 0.6, 0.42, 0.25]) {
    const url = canvas.toDataURL('image/jpeg', q)
    if (url.startsWith('data:image/jpeg') && url.length <= MAX_THUMB_BYTES) return url
  }
  return null
}

/** Renders a 480×300 top-down thumbnail (WebP ≤ 60 KB); returns null on any error without throwing. */
export async function projectThumb({config, design, obstacles = [], ground}: ThumbInput): Promise<string | null> {
  try {
    if (typeof document === 'undefined') return null
    const canvas = document.createElement('canvas')
    canvas.width = THUMB_WIDTH
    canvas.height = THUMB_HEIGHT
    const ctx = canvas.getContext('2d')
    if (!ctx) return null

    const vp = computeThumbViewport(config, THUMB_WIDTH, THUMB_HEIGHT, THUMB_MARGIN)

    // Plain fallback background when no satellite image is available.
    ctx.fillStyle = '#eef0ec'
    ctx.fillRect(0, 0, THUMB_WIDTH, THUMB_HEIGHT)

    let drewGround = false
    if (ground?.url && ground.frame && sameFrame(ground.frame, config)) {
      const img = await loadImage(ground.url)
      if (img) {
        const tl = projectToThumb(vp, {x: 0, y: config.roof_height_m})
        ctx.imageSmoothingQuality = 'high'
        ctx.drawImage(img, tl.x, tl.y, config.roof_width_m * vp.scale, config.roof_height_m * vp.scale)
        drewGround = true
      }
    }

    const roofRing = outerRoof(config)
    if (!drewGround && tracePoly(ctx, vp, roofRing)) {
      ctx.fillStyle = '#dde2da'
      ctx.fill()
    }

    if (config.roof_faces && config.roof_faces.length > 0) {
      ctx.lineWidth = 1.25
      ctx.strokeStyle = 'rgba(242, 169, 27, 0.7)'
      for (const face of config.roof_faces) {
        if (tracePoly(ctx, vp, face.polygon)) {
          if (!drewGround) {
            ctx.fillStyle = face.installable ? '#dde2da' : '#cfd5cc'
            ctx.fill()
          }
          ctx.stroke()
        }
      }
    }

    if (config.roof_openings && config.roof_openings.length > 0) {
      ctx.save()
      ctx.lineWidth = 1.25
      ctx.strokeStyle = 'rgba(242, 169, 27, 0.8)'
      for (const hole of config.roof_openings) {
        if (tracePoly(ctx, vp, hole)) {
          if (!drewGround) {
            ctx.fillStyle = '#eef0ec'
            ctx.fill()
          }
          ctx.stroke()
        }
      }
      ctx.restore()
    }

    // Rooftop obstacles
    for (const o of obstacles) {
      if (o.scope !== 'roof') continue
      if (tracePoly(ctx, vp, footprint(o))) {
        ctx.fillStyle = 'rgba(71, 85, 105, 0.58)'
        ctx.fill()
        ctx.lineWidth = 1
        ctx.strokeStyle = 'rgba(30, 41, 59, 0.75)'
        ctx.stroke()
      }
    }

    // Gold roof outline (#f2a91b)
    if (tracePoly(ctx, vp, roofRing)) {
      ctx.lineWidth = 2.5
      ctx.lineJoin = 'round'
      ctx.strokeStyle = '#f2a91b'
      ctx.stroke()
    }

    // Black panels with aluminum frame
    if (design?.panels && design.panels.length > 0) {
      ctx.fillStyle = '#141820'
      ctx.strokeStyle = '#cfd6de'
      ctx.lineWidth = 1
      ctx.lineJoin = 'miter'
      for (const panel of design.panels) {
        if (tracePoly(ctx, vp, panelCorners(panel))) {
          ctx.fill()
          ctx.stroke()
        }
      }
    }

    return encodeWebp(canvas)
  } catch {
    return null
  }
}
