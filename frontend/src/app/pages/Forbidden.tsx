import { useTranslation } from 'react-i18next';
import { House, ShieldAlert } from 'lucide-react';
import { ButtonLink } from '@/components/ui/Button';
import { useDocumentTitle } from '@/lib/hooks';
import { StatusPage } from './StatusPage';

export function Forbidden() {
  const { t } = useTranslation('common');
  useDocumentTitle(t('pages.forbidden.title'));
  return (
    <StatusPage
      icon={<ShieldAlert />}
      code="403"
      title={t('pages.forbidden.title')}
      message={t('pages.forbidden.message')}
      actions={
        <ButtonLink to="/" leftIcon={<House className="size-4" aria-hidden="true" />}>
          {t('actions.goHome')}
        </ButtonLink>
      }
    />
  );
}

export default Forbidden;
