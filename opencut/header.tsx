import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { ExportButton } from '@/components/editor/export-button';
import { ShortcutsDialog } from '@/actions/components/shortcuts-dialog';
import { ThemeToggle } from '@/components/theme-toggle';
import { useEditor } from '@/editor/use-editor';
import {
  ArrowLeftToLine,
  ArrowRightToLine,
  Music,
  Undo2,
  Redo2,
  Keyboard,
  Languages,
  Loader2,
} from 'lucide-react';
import { toast } from 'sonner';
import { bridge, moveClip } from './transfer';
import { chooseLocale, t, useLocale } from './i18n';
import { subscribe, getStatus } from './storage';

export function EditorHeader() {
  const editor = useEditor();
  const locale = useLocale();
  const name = useEditor((e) => e.project.getActive().metadata.name);
  const [shortcuts, setShortcuts] = useState(false);
  const [reading, setReading] = useState(false);
  useEffect(() => {
    parent.postMessage({ type: 'frame:locale', locale }, location.origin);
  }, [locale]);
  const upload = useRef<HTMLInputElement>(null);
  const status = useSyncExternalStore(subscribe, getStatus);
  useEffect(() => {
    const host = bridge(editor);
    Object.assign(window, { frameEditor: host });
    parent.postMessage('frame:ready', location.origin);
    function beforeUnload(event: BeforeUnloadEvent) {
      if (host.dirty() || host.busy()) {
        event.preventDefault();
        event.returnValue = true;
      }
    }
    window.addEventListener('beforeunload', beforeUnload);
    return () => window.removeEventListener('beforeunload', beforeUnload);
  }, [editor]);
  return (
    <header className="frame-head">
      <strong>
        OpenCut <small>Classic</small>
      </strong>
      <span className="frame-title" title={name}>
        {name}
      </span>
      <span className="frame-saved" role="status">
        {t(status)}
      </span>
      <div className="frame-actions">
        <label className="frame-language" title={t('Editor language')}>
          <Languages size={16} aria-hidden="true" />
          <select
            aria-label={t('Editor language')}
            value={locale}
            onChange={(e) => chooseLocale(e.target.value)}
          >
            <option lang="zh-CN" value="zh-CN">
              简体中文
            </option>
            <option lang="en" value="en">
              English
            </option>
          </select>
        </label>
        <button
          title={t('Undo edit') + '  ⌘ Z'}
          aria-label={t('Undo edit')}
          onClick={() => editor.command.undo()}
        >
          <Undo2 size={17} />
        </button>
        <button
          title={t('Redo edit') + '  ⌘ ⇧ Z'}
          aria-label={t('Redo edit')}
          onClick={() => editor.command.redo()}
        >
          <Redo2 size={17} />
        </button>
        <button
          title={t('Editor shortcuts')}
          aria-label={t('Editor shortcuts')}
          onClick={() => setShortcuts(true)}
        >
          <Keyboard size={17} />
        </button>
        <button
          title={t('Move selected clip one position earlier')}
          aria-label={t('Move clip earlier')}
          onClick={() => moveClip(editor, -1)}
        >
          <ArrowLeftToLine size={17} />
        </button>
        <button
          title={t('Move selected clip one position later')}
          aria-label={t('Move clip later')}
          onClick={() => moveClip(editor, 1)}
        >
          <ArrowRightToLine size={17} />
        </button>
        <button disabled={reading} onClick={() => upload.current?.click()}>
          {reading ? <Loader2 className="animate-spin" size={16} /> : <Music size={16} />}
          {t('Background music')}
        </button>
        <input
          hidden
          ref={upload}
          type="file"
          accept="audio/*,.m4a,.wav,.mp3,.flac"
          onChange={async (e) => {
            const file = e.target.files?.[0];
            if (!file) return;
            e.target.value = '';
            setReading(true);
            try {
              await bridge(editor).append([file]);
            } catch (error) {
              toast.error(error.message);
            } finally {
              setReading(false);
            }
          }}
        />
      </div>
      <ShortcutsDialog isOpen={shortcuts} onOpenChange={setShortcuts} />
      <ThemeToggle />
      <ExportButton />
    </header>
  );
}
