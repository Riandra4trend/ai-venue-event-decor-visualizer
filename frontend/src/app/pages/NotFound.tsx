import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router';
import { ArrowLeft, FileQuestion, House } from 'lucide-react';
import { Button, ButtonLink } from '@/components/ui/Button';
import { useDocumentTitle } from '@/lib/hooks';
import { homePathFor } from '../paths';
import { StatusPage } from './StatusPage';

export function NotFound() {
  const { t } = useTranslation('common');
  const navigate = useNavigate();
  const { pathname } = useLocation();
  useDocumentTitle(t('pages.notFound.title'));
  return (
    <StatusPage
      icon={<FileQuestion />}
      code="404"
      title={t('pages.notFound.title')}
      message={t('pages.notFound.message')}
      actions={
        <>
          <Button variant="secondary" leftIcon={<ArrowLeft className="size-4" aria-hidden="true" />} onClick={() => navigate(-1)}>
            {t('actions.goBack')}
          </Button>
          <ButtonLink to={homePathFor(pathname)} leftIcon={<House className="size-4" aria-hidden="true" />}>
            {t('actions.goHome')}
          </ButtonLink>
        </>
      }
    />
  );
}

export default NotFound;
