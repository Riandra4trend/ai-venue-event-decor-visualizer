/**
 * Instant recolor (ARCHITECTURE §2.12): CPU reference implementation + WebGL2 renderer, matching
 * `backend/app/imaging/recolor.py`. See `cpu.ts` for the formula and `renderer.ts` for the renderer.
 */
export type { ImageDataLike, MaskBuffer, MaskData, RecolorBackend, RecolorLayer, RecolorTarget } from './types';
export {
  computeZoneStats,
  createImageDataLike,
  createLightnessCache,
  maskHasSelection,
  oklabLightness,
  RECOLOR_LUT_SIZE,
  recolorImageData,
  recolorResolved,
  resampleMask,
  resolveTarget,
  toAlphaMask,
  type ResolvedLayer,
} from './cpu';
export {
  fitSize,
  RecolorRenderer,
  sourceSize,
  type RecolorImageSource,
  type RecolorMaskSource,
  type RecolorRendererOptions,
  type RecolorRendererState,
  type ZoneRecolor,
} from './renderer';
export { MAX_ZONES_PER_PASS } from './shaders';
export { useRecolorRenderer, type UseRecolorRenderer } from './useRecolorRenderer';
