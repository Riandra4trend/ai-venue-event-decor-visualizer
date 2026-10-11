/**
 * File validation and upload helpers (multipart via `api.upload`, with progress and cancel).
 *
 *   const { accepted, rejected } = validateFiles(files, { accept: IMAGE_ACCEPT, maxSizeMB: 25, maxFiles: 8 });
 *   const up = useUpload<PhotoOut>();
 *   await up.upload(`/venues/${id}/photos`, buildFormData({ file, shot_type: 'aisle' }));
 *   // up.progress (0..1), up.status, up.error, up.abort()
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type UploadOptions } from '@/api/client';
import { ApiError, isAbortError, toApiError } from '@/api/errors';

/** Server limit (`MAX_UPLOAD_MB`, ARCHITECTURE §2.1). */
export const MAX_UPLOAD_MB = 25;

/** Photos accepted by the backend (JPEG/PNG/WebP/HEIC). HEIC often has an empty MIME type → extensions. */
export const IMAGE_ACCEPT = 'image/jpeg,image/png,image/webp,image/heic,image/heif,.jpg,.jpeg,.png,.webp,.heic,.heif';
export const PNG_ACCEPT = 'image/png,.png';
export const GLB_ACCEPT = 'model/gltf-binary,.glb';
export const USDZ_ACCEPT = 'model/vnd.usdz+zip,model/usd,.usdz';
export const PDF_ACCEPT = 'application/pdf,.pdf';

export type FileRejectionReason = 'type' | 'size' | 'count' | 'empty';

export interface FileRejection {
  file: File;
  reason: FileRejectionReason;
}

export interface FileValidationOptions {
  /** HTML `accept` syntax: MIME types, `type/*` wildcards and `.ext` extensions, comma-separated. */
  accept?: string;
  maxSizeMB?: number;
  maxFiles?: number;
  /** Files already selected (counts towards `maxFiles`). */
  existingCount?: number;
}

export function parseAccept(accept?: string): string[] {
  return (accept ?? '')
    .split(',')
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
}

/** Whether a file matches an `accept` string (empty accept → everything). */
export function matchesAccept(file: Pick<File, 'name' | 'type'>, accept?: string): boolean {
  const tokens = parseAccept(accept);
  if (!tokens.length) return true;
  const name = (file.name || '').toLowerCase();
  const type = (file.type || '').toLowerCase();
  return tokens.some((token) => {
    if (token.startsWith('.')) return name.endsWith(token);
    if (token.endsWith('/*')) return !!type && type.startsWith(token.slice(0, -1));
    return !!type && type === token;
  });
}

/** Splits files into accepted/rejected according to type, size, emptiness and count limits. */
export function validateFiles(files: readonly File[], options: FileValidationOptions = {}): {
  accepted: File[];
  rejected: FileRejection[];
} {
  const accepted: File[] = [];
  const rejected: FileRejection[] = [];
  const maxBytes = options.maxSizeMB && options.maxSizeMB > 0 ? options.maxSizeMB * 1024 * 1024 : Infinity;
  const remaining =
    options.maxFiles && options.maxFiles > 0 ? Math.max(0, options.maxFiles - (options.existingCount ?? 0)) : Infinity;
  for (const file of files) {
    if (!matchesAccept(file, options.accept)) rejected.push({ file, reason: 'type' });
    else if (file.size === 0) rejected.push({ file, reason: 'empty' });
    else if (file.size > maxBytes) rejected.push({ file, reason: 'size' });
    else if (accepted.length >= remaining) rejected.push({ file, reason: 'count' });
    else accepted.push(file);
  }
  return { accepted, rejected };
}

type FormValue = string | number | boolean | Blob | null | undefined;

/**
 * FormData from a plain object. Arrays append the key repeatedly (`photos[]`-style fields: pass the
 * key exactly as the endpoint expects, e.g. `photos`); objects other than Blobs are JSON-encoded;
 * null/undefined are skipped. Files keep their name.
 */
export function buildFormData(fields: Record<string, FormValue | readonly FormValue[] | Record<string, unknown>>): FormData {
  const form = new FormData();
  const append = (key: string, value: FormValue | Record<string, unknown>) => {
    if (value === null || value === undefined) return;
    if (typeof Blob !== 'undefined' && value instanceof Blob) {
      const name = typeof File !== 'undefined' && value instanceof File ? value.name : 'blob';
      form.append(key, value, name);
    } else if (typeof value === 'object') form.append(key, JSON.stringify(value));
    else form.append(key, String(value));
  };
  for (const [key, value] of Object.entries(fields)) {
    if (Array.isArray(value)) for (const v of value) append(key, v as FormValue);
    else append(key, value as FormValue | Record<string, unknown>);
  }
  return form;
}

export type UploadStatus = 'idle' | 'uploading' | 'success' | 'error' | 'cancelled';

export interface UseUploadResult<T> {
  upload: (path: string, formData: FormData, options?: Omit<UploadOptions, 'signal' | 'onProgress'>) => Promise<T>;
  /** 0..1, or null when the size is unknown. */
  progress: number | null;
  status: UploadStatus;
  error: ApiError | null;
  result: T | null;
  isUploading: boolean;
  abort: () => void;
  reset: () => void;
}

/**
 * Tracks one upload at a time (starting a new one aborts the previous). Unmounting aborts too.
 * `upload()` rejects like `api.upload` (an aborted upload rejects with an AbortError).
 */
export function useUpload<T = unknown>(): UseUploadResult<T> {
  const [progress, setProgress] = useState<number | null>(null);
  const [status, setStatus] = useState<UploadStatus>('idle');
  const [error, setError] = useState<ApiError | null>(null);
  const [result, setResult] = useState<T | null>(null);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  const upload = useCallback(
    async (path: string, formData: FormData, options: Omit<UploadOptions, 'signal' | 'onProgress'> = {}) => {
      controller.current?.abort();
      const ctrl = new AbortController();
      controller.current = ctrl;
      setStatus('uploading');
      setProgress(0);
      setError(null);
      setResult(null);
      try {
        const res = await api.upload<T>(path, formData, {
          ...options,
          signal: ctrl.signal,
          onProgress: (p) => {
            if (mounted.current && controller.current === ctrl) setProgress(p.fraction);
          },
        });
        if (mounted.current && controller.current === ctrl) {
          setResult(res);
          setProgress(1);
          setStatus('success');
        }
        return res;
      } catch (err) {
        if (mounted.current && controller.current === ctrl) {
          if (isAbortError(err)) setStatus('cancelled');
          else {
            setError(toApiError(err));
            setStatus('error');
          }
        }
        throw err;
      }
    },
    [],
  );

  const abort = useCallback(() => controller.current?.abort(), []);
  const reset = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    setProgress(null);
    setStatus('idle');
    setError(null);
    setResult(null);
  }, []);

  return { upload, progress, status, error, result, isUploading: status === 'uploading', abort, reset };
}
