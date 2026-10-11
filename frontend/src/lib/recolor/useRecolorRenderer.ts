import { useCallback, useEffect, useRef, useState } from 'react';
import { RecolorRenderer, type RecolorRendererOptions, type RecolorRendererState } from './renderer';

export interface UseRecolorRenderer {
  /** Attach to the `<canvas>` that should display the recolored image. */
  canvasRef: (canvas: HTMLCanvasElement | null) => (() => void) | undefined;
  /** The renderer once the canvas is mounted (null before mount / after unmount / on error). */
  renderer: RecolorRenderer | null;
  /** `webgl2`, `cpu` or `lost` (GPU context temporarily lost). */
  state: RecolorRendererState | null;
  error: Error | null;
}

/**
 * Creates a `RecolorRenderer` bound to a canvas element for the lifetime of that element.
 *
 *   const { canvasRef, renderer } = useRecolorRenderer();
 *   useEffect(() => { if (renderer && img) { renderer.setImage(img); renderer.render(); } }, [renderer, img]);
 *   return <canvas ref={canvasRef} className="w-full h-auto" />;
 *
 * Options are read when the canvas mounts (changing them later has no effect).
 */
export function useRecolorRenderer(options: Omit<RecolorRendererOptions, 'canvas'> = {}): UseRecolorRenderer {
  const optionsRef = useRef(options);
  useEffect(() => {
    optionsRef.current = options;
  });
  const [renderer, setRenderer] = useState<RecolorRenderer | null>(null);
  const [state, setState] = useState<RecolorRendererState | null>(null);
  const [error, setError] = useState<Error | null>(null);

  const canvasRef = useCallback((canvas: HTMLCanvasElement | null) => {
    if (!canvas) return undefined;
    let instance: RecolorRenderer;
    try {
      instance = new RecolorRenderer({
        ...optionsRef.current,
        canvas,
        onStateChange: (s) => {
          setState(s);
          optionsRef.current.onStateChange?.(s);
        },
      });
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
      return undefined;
    }
    setError(null);
    setRenderer(instance);
    setState(instance.state);
    return () => {
      instance.dispose();
      setRenderer((current) => (current === instance ? null : current));
    };
  }, []);

  return { canvasRef, renderer, state, error };
}
