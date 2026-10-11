import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Wifi, WifiOff } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useOnlineStatus } from '@/lib/hooks';

/**
 * Announces loss of connectivity (venues often have weak signal) and, briefly, its return.
 * `floating` overlays it at the top (full-screen AR/3D pages) instead of pushing content down.
 */
export function OfflineBanner({ floating = false }: { floating?: boolean }) {
  const { t } = useTranslation('common');
  const online = useOnlineStatus();
  const [showBack, setShowBack] = useState(false);
  const wasOffline = useRef(!online);

  useEffect(() => {
    if (!online) {
      wasOffline.current = true;
      setShowBack(false);
      return;
    }
    if (!wasOffline.current) return;
    wasOffline.current = false;
    setShowBack(true);
    const timer = setTimeout(() => setShowBack(false), 3500);
    return () => clearTimeout(timer);
  }, [online]);

  const visible = !online || showBack;
  return (
    <div role="status" aria-live="polite" className={cn(floating && 'pointer-events-none fixed inset-x-0 top-0 z-[55] pt-safe')}>
      {visible && (
        <div
          className={cn(
            'flex items-center justify-center gap-2 px-4 py-2 text-center text-sm font-medium',
            online ? 'bg-success-700 text-white' : 'bg-warning-100 text-warning-800',
            floating && 'mx-auto mt-2 w-fit rounded-full shadow-md',
          )}
        >
          {online ? <Wifi className="size-4 shrink-0" aria-hidden="true" /> : <WifiOff className="size-4 shrink-0" aria-hidden="true" />}
          <span>{online ? t('offline.back') : t('offline.message')}</span>
        </div>
      )}
    </div>
  );
}
