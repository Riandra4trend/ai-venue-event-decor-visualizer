/**
 * Images produced or altered by AI always carry a visible label (DV-FR-70/31/111): "AI preview",
 * "Inspiration — not from catalog" or "AR preview". The backend also burns a badge into the file; this
 * overlay keeps the label visible in every UI surface, localized, and in a corner that does not cover the
 * burned-in badge (bottom-right).
 */
import { useEffect, useState, type ImgHTMLAttributes, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Box, ImageOff, Lightbulb, Sparkles } from 'lucide-react';
import { cn } from '@/lib/cn';

export type AIBadgeVariant = 'ai' | 'inspiration' | 'ar';

const badgeStyles: Record<AIBadgeVariant, { cls: string; icon: ReactNode; key: string }> = {
  ai: { cls: 'bg-surface-inverse/75 text-white', icon: <Sparkles aria-hidden="true" />, key: 'media.badge.ai' },
  inspiration: { cls: 'bg-gold-800/85 text-white', icon: <Lightbulb aria-hidden="true" />, key: 'media.badge.inspiration' },
  ar: { cls: 'bg-info-800/80 text-white', icon: <Box aria-hidden="true" />, key: 'media.badge.ar' },
};

export function AIBadge({ variant = 'ai', className }: { variant?: AIBadgeVariant; className?: string }) {
  const { t } = useTranslation('common');
  const style = badgeStyles[variant];
  return (
    <span
      className={cn(
        'pointer-events-none inline-flex select-none items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold leading-5 shadow-sm backdrop-blur-sm [&_svg]:size-3.5',
        style.cls,
        className,
      )}
    >
      {style.icon}
      {t(style.key)}
    </span>
  );
}

const positions = {
  'top-left': 'left-2 top-2',
  'top-right': 'right-2 top-2',
  'bottom-left': 'bottom-2 left-2',
  'bottom-right': 'bottom-2 right-2',
} as const;

export interface AIImageProps extends Omit<ImgHTMLAttributes<HTMLImageElement>, 'src' | 'alt'> {
  src: string | null | undefined;
  alt: string;
  /** Label overlay; `none` for images that are not AI-generated (e.g. original venue photos). */
  variant?: AIBadgeVariant | 'none';
  badgePosition?: keyof typeof positions;
  /** CSS aspect-ratio of the frame (e.g. `4/3` or 1.5); keeps layout stable while loading. */
  aspectRatio?: string | number;
  fit?: 'cover' | 'contain';
  className?: string;
  imgClassName?: string;
  /** Rendered instead of the default "image could not be loaded" placeholder. */
  fallback?: ReactNode;
}

export function AIImage({
  src,
  alt,
  variant = 'ai',
  badgePosition = 'top-left',
  aspectRatio,
  fit = 'cover',
  className,
  imgClassName,
  fallback,
  onLoad,
  onError,
  loading = 'lazy',
  ...imgProps
}: AIImageProps) {
  const { t } = useTranslation('common');
  const [state, setState] = useState<'loading' | 'loaded' | 'error'>(src ? 'loading' : 'error');

  useEffect(() => {
    setState(src ? 'loading' : 'error');
  }, [src]);

  return (
    <figure
      className={cn('relative m-0 overflow-hidden rounded-lg bg-surface-muted', className)}
      style={aspectRatio !== undefined ? { aspectRatio: String(aspectRatio) } : undefined}
    >
      {state === 'loading' && <div className="skeleton-shimmer absolute inset-0" aria-hidden="true" />}
      {state === 'error' ? (
        (fallback ?? (
          <div
            role="img"
            aria-label={alt}
            className="flex size-full min-h-32 flex-col items-center justify-center gap-2 p-4 text-center text-sm text-fg-subtle"
          >
            <ImageOff className="size-6" aria-hidden="true" />
            <span>{t('media.imageFailed')}</span>
          </div>
        ))
      ) : (
        <img
          src={src ?? undefined}
          alt={alt}
          loading={loading}
          decoding="async"
          draggable={false}
          onLoad={(e) => {
            setState('loaded');
            onLoad?.(e);
          }}
          onError={(e) => {
            setState('error');
            onError?.(e);
          }}
          className={cn(
            'block size-full transition-opacity duration-300',
            fit === 'cover' ? 'object-cover' : 'object-contain',
            state === 'loaded' ? 'opacity-100' : 'opacity-0',
            imgClassName,
          )}
          {...imgProps}
        />
      )}
      {variant !== 'none' && state !== 'error' && <AIBadge variant={variant} className={cn('absolute', positions[badgePosition])} />}
    </figure>
  );
}
