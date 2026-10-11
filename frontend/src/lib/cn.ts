import { clsx, type ClassValue } from 'clsx';

/** Joins class names (clsx semantics: strings, arrays, `{ cls: condition }` objects; falsy values skipped). */
export function cn(...inputs: ClassValue[]): string {
  return clsx(inputs);
}
