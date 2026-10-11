/**
 * File picker with drag & drop, a "Browse" button and (on touch devices) a "Take photo" button that opens
 * the rear camera (`capture="environment"`). Files are validated against `accept`, `maxSizeMB`, `maxFiles`
 * (+ `existingCount`) and emptiness; accepted files go to `onFiles`, rejected ones are listed with
 * localized reasons (and passed to `onReject`).
 */
import { useId, useRef, useState, type DragEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Camera, Upload } from 'lucide-react';
import { cn } from '@/lib/cn';
import { isTouchDevice } from '@/lib/device';
import { formatBytes } from '@/lib/format';
import { parseAccept, validateFiles, type FileRejection } from '@/lib/upload';
import { Button } from './Button';

export interface FileDropProps {
  onFiles: (files: File[]) => void;
  onReject?: (rejections: FileRejection[]) => void;
  accept?: string;
  multiple?: boolean;
  maxFiles?: number;
  maxSizeMB?: number;
  /** Files already chosen elsewhere (counts toward `maxFiles`). */
  existingCount?: number;
  /** Offer a camera button: `true`/`'environment'` (rear) or `'user'` (front). Shown on touch devices. */
  capture?: boolean | 'environment' | 'user';
  /** Show the camera button even on non-touch devices. */
  forceCameraButton?: boolean;
  disabled?: boolean;
  title?: ReactNode;
  hint?: ReactNode;
  compact?: boolean;
  className?: string;
  /** Visually hidden label for the browse input (defaults to the title). */
  inputLabel?: string;
}

function describeAccept(accept?: string): string {
  const tokens = parseAccept(accept);
  const exts = tokens.filter((t) => t.startsWith('.')).map((t) => t.slice(1).toUpperCase());
  if (exts.length) return Array.from(new Set(exts)).join(', ');
  return tokens.map((t) => t.replace('/*', '').replace(/^.*\//, '').toUpperCase()).join(', ');
}

export function FileDrop({
  onFiles,
  onReject,
  accept,
  multiple = false,
  maxFiles,
  maxSizeMB,
  existingCount = 0,
  capture,
  forceCameraButton,
  disabled,
  title,
  hint,
  compact,
  className,
  inputLabel,
}: FileDropProps) {
  const { t } = useTranslation('common');
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const browseRef = useRef<HTMLInputElement>(null);
  const cameraRef = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const [dragging, setDragging] = useState(false);
  const [messages, setMessages] = useState<string[]>([]);
  const limit = multiple ? maxFiles : 1;
  const showCamera = !!capture && (forceCameraButton || isTouchDevice());
  const heading = title ?? (multiple ? t('fileDrop.title') : t('fileDrop.titleSingle'));

  const handle = (list: FileList | File[] | null) => {
    if (disabled) {
      setMessages([t('fileDrop.errors.disabled')]);
      return;
    }
    const files = Array.from(list ?? []);
    if (!files.length) return;
    const { accepted, rejected } = validateFiles(files, { accept, maxSizeMB, maxFiles: limit, existingCount });
    const msgs: string[] = [];
    let countReported = false;
    for (const r of rejected) {
      if (r.reason === 'count') {
        if (!countReported) msgs.push(t('fileDrop.errors.count', { max: limit }));
        countReported = true;
      } else if (r.reason === 'size') {
        msgs.push(t('fileDrop.errors.size', { name: r.file.name, max: formatBytes((maxSizeMB ?? 0) * 1024 * 1024) }));
      } else if (r.reason === 'empty') msgs.push(t('fileDrop.errors.empty', { name: r.file.name }));
      else msgs.push(t('fileDrop.errors.type', { name: r.file.name }));
    }
    setMessages(msgs);
    if (rejected.length) onReject?.(rejected);
    if (accepted.length) onFiles(accepted);
  };

  const onDrag = (e: DragEvent<HTMLDivElement>, kind: 'enter' | 'over' | 'leave' | 'drop') => {
    if (!Array.from(e.dataTransfer?.types ?? []).includes('Files')) return;
    e.preventDefault();
    e.stopPropagation();
    if (kind === 'enter') {
      dragDepth.current += 1;
      setDragging(true);
    } else if (kind === 'over') {
      e.dataTransfer.dropEffect = disabled ? 'none' : 'copy';
    } else if (kind === 'leave') {
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (dragDepth.current === 0) setDragging(false);
    } else {
      dragDepth.current = 0;
      setDragging(false);
      handle(e.dataTransfer.files);
    }
  };

  const hints: string[] = [];
  if (accept) hints.push(t('fileDrop.hintTypes', { types: describeAccept(accept) }));
  if (maxSizeMB) hints.push(t('fileDrop.hintSize', { size: formatBytes(maxSizeMB * 1024 * 1024) }));
  if (multiple && maxFiles) hints.push(t('fileDrop.hintCount', { count: maxFiles }));

  return (
    <div className={cn('flex flex-col gap-2', className)}>
      <div
        onDragEnter={(e) => onDrag(e, 'enter')}
        onDragOver={(e) => onDrag(e, 'over')}
        onDragLeave={(e) => onDrag(e, 'leave')}
        onDrop={(e) => onDrag(e, 'drop')}
        aria-disabled={disabled || undefined}
        className={cn(
          'flex flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed text-center transition-colors',
          compact ? 'px-4 py-5' : 'px-6 py-10',
          dragging && !disabled ? 'border-accent-700 bg-accent-50' : 'border-border-strong bg-surface',
          disabled && 'opacity-60',
        )}
      >
        {!compact && (
          <div className="flex size-12 items-center justify-center rounded-full bg-gold-50 text-gold-700" aria-hidden="true">
            <Upload className="size-6" />
          </div>
        )}
        <div>
          <p className="text-sm font-semibold text-fg">{dragging ? t('fileDrop.dropNow') : heading}</p>
          {(hint || hints.length > 0) && <p className="mt-1 text-xs text-fg-muted">{hint ?? hints.join(' · ')}</p>}
        </div>
        <div className="flex flex-wrap items-center justify-center gap-2">
          <Button
            variant="secondary"
            size={compact ? 'sm' : 'md'}
            disabled={disabled}
            leftIcon={<Upload className="size-4" aria-hidden="true" />}
            onClick={() => browseRef.current?.click()}
          >
            {t('fileDrop.browse')}
          </Button>
          {showCamera && (
            <Button
              variant="outline"
              size={compact ? 'sm' : 'md'}
              disabled={disabled}
              leftIcon={<Camera className="size-4" aria-hidden="true" />}
              onClick={() => cameraRef.current?.click()}
            >
              {t('fileDrop.camera')}
            </Button>
          )}
        </div>
        <input
          ref={browseRef}
          id={`${id}-browse`}
          type="file"
          className="sr-only"
          tabIndex={-1}
          aria-label={inputLabel ?? (typeof heading === 'string' ? heading : t('fileDrop.browse'))}
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          onChange={(e) => {
            handle(e.target.files);
            e.target.value = '';
          }}
        />
        {showCamera && (
          <input
            ref={cameraRef}
            type="file"
            className="sr-only"
            tabIndex={-1}
            aria-label={t('fileDrop.camera')}
            accept="image/*"
            capture={capture === 'user' ? 'user' : 'environment'}
            disabled={disabled}
            onChange={(e) => {
              handle(e.target.files);
              e.target.value = '';
            }}
          />
        )}
      </div>
      {messages.length > 0 && (
        <ul role="alert" className="flex flex-col gap-1 text-sm text-danger-700">
          {messages.map((m, i) => (
            <li key={i}>{m}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
