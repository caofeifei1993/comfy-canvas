import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { ExportButton } from '@/components/editor/export-button';
import { ShortcutsDialog } from '@/actions/components/shortcuts-dialog';
import { ThemeToggle } from '@/components/theme-toggle';
import { useEditor } from '@/editor/use-editor';
import { ArrowLeftToLine, ArrowRightToLine, Music, Undo2, Redo2, Keyboard, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { bridge, moveClip } from './transfer';
import { subscribe, getStatus } from './storage';

export function EditorHeader() {
  const editor = useEditor();
  const name = useEditor((e) => e.project.getActive().metadata.name);
  const [shortcuts, setShortcuts] = useState(false);
  const [reading, setReading] = useState(false);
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
        {status}
      </span>
      <div className="frame-actions">
        <button title="撤销剪辑  ⌘ Z" aria-label="撤销剪辑" onClick={() => editor.command.undo()}>
          <Undo2 size={17} />
        </button>
        <button title="重做剪辑  ⌘ ⇧ Z" aria-label="重做剪辑" onClick={() => editor.command.redo()}>
          <Redo2 size={17} />
        </button>
        <button title="剪辑快捷键" aria-label="剪辑快捷键" onClick={() => setShortcuts(true)}>
          <Keyboard size={17} />
        </button>
        <button title="选中的主轨片段前移一位" aria-label="片段前移" onClick={() => moveClip(editor, -1)}>
          <ArrowLeftToLine size={17} />
        </button>
        <button title="选中的主轨片段后移一位" aria-label="片段后移" onClick={() => moveClip(editor, 1)}>
          <ArrowRightToLine size={17} />
        </button>
        <button disabled={reading} onClick={() => upload.current?.click()}>
          {reading ? <Loader2 className="animate-spin" size={16} /> : <Music size={16} />}背景音乐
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
