import { cn } from '@/lib/cn';

const palette = [
  'bg-accent-100 text-accent-900',
  'bg-gold-100 text-gold-900',
  'bg-success-100 text-success-800',
  'bg-info-100 text-info-800',
  'bg-warning-100 text-warning-800',
  'bg-surface-sunken text-fg',
];

/** "Rina Kartika" → "RK"; single names → first two letters. */
export function initials(name: string | null | undefined): string {
  const parts = (name ?? '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  if (parts.length === 1) return Array.from(parts[0]!).slice(0, 2).join('').toUpperCase();
  return (Array.from(parts[0]!)[0]! + Array.from(parts[parts.length - 1]!)[0]!).toUpperCase();
}

function hash(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
}

const sizes = { xs: 'size-6 text-[10px]', sm: 'size-8 text-xs', md: 'size-10 text-sm', lg: 'size-12 text-base' } as const;

export interface AvatarProps {
  name: string | null | undefined;
  src?: string | null;
  size?: keyof typeof sizes;
  className?: string;
  /** Decorative avatars next to a visible name should be hidden from screen readers. */
  decorative?: boolean;
}

export function Avatar({ name, src, size = 'md', className, decorative = true }: AvatarProps) {
  const label = name ?? '';
  const color = palette[hash(label) % palette.length];
  return (
    <span
      className={cn('inline-flex shrink-0 select-none items-center justify-center overflow-hidden rounded-full font-semibold', sizes[size], !src && color, className)}
      aria-hidden={decorative || undefined}
      role={decorative ? undefined : 'img'}
      aria-label={decorative ? undefined : label}
    >
      {src ? <img src={src} alt="" className="size-full object-cover" /> : initials(label)}
    </span>
  );
}
