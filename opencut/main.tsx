import { createRoot } from 'react-dom/client';
import { ThemeProvider } from 'next-themes';
import { EditorCore } from '@/core';
import { Toaster } from '@/components/ui/sonner';
import { TooltipProvider } from '@/components/ui/tooltip';
import Editor from '@/app/editor/[project_id]/page';
import { initialize } from './storage';
import { t, useLocale } from './i18n';
import '@/app/globals.css';
import './frame.css';

// Rerender in place. Do not remount Editor or reload the active project.
function LocalEditor() {
  useLocale();
  return <Editor />;
}

const root = document.getElementById('root')!;
initialize(EditorCore.getInstance())
  .then(() => {
    createRoot(root).render(
      <ThemeProvider attribute="class" storageKey="frame-cut-theme" defaultTheme="dark">
        <TooltipProvider>
          <Toaster />
          <LocalEditor />
        </TooltipProvider>
      </ThemeProvider>,
    );
  })
  .catch((error) => {
    root.textContent = t('Failed to load OpenCut project') + ' · ' + t(error.message);
    parent.postMessage({ type: 'frame:failed', message: root.textContent }, location.origin);
  });
