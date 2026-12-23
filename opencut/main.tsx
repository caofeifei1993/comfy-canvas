import { createRoot } from 'react-dom/client';
import { ThemeProvider } from 'next-themes';
import { EditorCore } from '@/core';
import { Toaster } from '@/components/ui/sonner';
import { TooltipProvider } from '@/components/ui/tooltip';
import Editor from '@/app/editor/[project_id]/page';
import { initialize } from './storage';
import '@/app/globals.css';
import './frame.css';

const root = document.getElementById('root')!;
initialize(EditorCore.getInstance())
  .then(() => {
    createRoot(root).render(
      <ThemeProvider attribute="class" storageKey="frame-cut-theme" defaultTheme="dark">
        <TooltipProvider>
          <Toaster />
          <Editor />
        </TooltipProvider>
      </ThemeProvider>,
    );
  })
  .catch((error) => {
    root.textContent = 'OpenCut 工程加载失败 · ' + error.message;
    parent.postMessage({ type: 'frame:failed', message: root.textContent }, location.origin);
  });
