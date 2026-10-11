import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
// i18n must initialise before any component renders (also sets <html lang>).
import '@/i18n';
import './index.css';
import { App } from '@/app/App';

const container = document.getElementById('root');
if (!container) throw new Error('Missing #root element in index.html');

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
