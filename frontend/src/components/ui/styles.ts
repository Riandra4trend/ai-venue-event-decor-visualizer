/** Shared class vocabularies for form controls (keeps Input/Select/Textarea visually identical). */

export const controlBase =
  'block w-full rounded-md border border-border-strong bg-surface text-fg shadow-xs transition-[border-color,box-shadow] duration-150 ' +
  'placeholder:text-fg-subtle focus:border-accent-700 focus:outline-none focus:ring-3 focus:ring-accent-100 ' +
  'disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-fg-subtle disabled:shadow-none ' +
  'read-only:bg-surface-muted';

export const controlInvalid = 'border-danger-600 focus:border-danger-600 focus:ring-danger-100';

/** 16 px text on phones prevents iOS zoom-on-focus; 14 px from `sm` up. */
export const controlSizes = {
  sm: 'h-8 px-2.5 text-base sm:text-sm',
  md: 'h-10 px-3 text-base sm:text-sm',
  lg: 'h-12 px-4 text-base',
} as const;

export type ControlSize = keyof typeof controlSizes;
