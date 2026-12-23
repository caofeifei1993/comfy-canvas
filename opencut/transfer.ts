import { t } from './i18n';
import { toast } from 'sonner';
import { EditorCore } from '@/core';
import { BatchCommand } from '@/commands';
import { InsertElementCommand } from '@/commands/timeline';
import { processMediaAssets } from '@/media/processing';
import { buildElementFromMedia } from '@/timeline/element-utils';
import { mediaTimeFromSeconds, roundMediaTime } from '@/wasm';
import { projectId, sourceFor, readFile, flush, saving } from './storage';

type Source = { source: string; name: string };
let importing = false;

async function append(inputs: (Source | File)[]) {
  if (importing) throw Error(t('Import in progress'));
  importing = true;
  const editor = EditorCore.getInstance();
  editor.playback.pause();
  try {
    const assets = [];
    for (const item of inputs) {
      let asset =
        item instanceof File
          ? undefined
          : editor.media.getAssets().find((a) => sourceFor(a.file) === item.source);
      if (!asset) {
        const file = item instanceof File ? item : await readFile(item.source, item.name);
        const [result] = await processMediaAssets({ files: [file] });
        if (!result?.duration || !['video', 'audio'].includes(result.type))
          throw Error(t('Cannot read audio or video · {0}', item.name));
        asset = await editor.media.addMediaAsset({ projectId, asset: result });
      }
      if (!asset?.duration) throw Error(t('Import failed · {0}', item.name));
      assets.push({ ...asset, name: item.name });
    }
    const main = editor.scenes.getActiveScene().tracks.main;
    let cursor = main.elements.reduce((end, clip) => Math.max(end, clip.startTime + clip.duration), 0);
    const start = cursor;
    const commands = assets.map((asset) => {
      const music = asset.type === 'audio';
      const duration = mediaTimeFromSeconds({ seconds: asset.duration });
      const element = buildElementFromMedia({
        mediaId: asset.id,
        mediaType: asset.type,
        name: asset.name,
        duration,
        startTime: roundMediaTime({ time: music ? 0 : cursor }),
      });
      if (!music) cursor += duration;
      else if (cursor && duration > cursor) {
        element.duration = roundMediaTime({ time: cursor });
        element.trimEnd = roundMediaTime({ time: duration - cursor });
      }
      return new InsertElementCommand({
        element,
        placement: music ? { mode: 'auto', trackType: 'audio' } : { mode: 'explicit', trackId: main.id },
      });
    });
    if (!commands.length) return;
    editor.command.execute({ command: new BatchCommand(commands) });
    editor.playback.seek({ time: roundMediaTime({ time: cursor === start ? 0 : start }) });
    await flush(editor);
  } finally {
    importing = false;
  }
}

// Submit the two moves as one native command. Preserve any gap between
// the clips, the outer boundaries of the pair and all other tracks.
export function moveClip(editor: EditorCore, direction: -1 | 1) {
  const main = editor.scenes.getActiveScene().tracks.main;
  const selection = editor.selection.getSelectedElements();
  const clips = [...main.elements].sort((a, b) => a.startTime - b.startTime);
  const i = clips.findIndex((c) => c.id === selection[0]?.elementId);
  if (selection.length !== 1 || i < 0) return toast(t('Select one video clip on the main track'));
  if (!clips[i + direction]) return toast(t('Already at the end of the track'));
  const left = clips[Math.min(i, i + direction)],
    right = clips[Math.max(i, i + direction)];
  const base = { sourceTrackId: main.id, targetTrackId: main.id };
  const next = roundMediaTime({ time: right.startTime + right.duration - left.duration });
  editor.playback.pause();
  editor.timeline.moveElements({
    moves: [
      { ...base, elementId: right.id, newStartTime: left.startTime },
      { ...base, elementId: left.id, newStartTime: next },
    ],
  });
  editor.selection.setSelectedElements({ elements: selection });
  editor.playback.seek({ time: direction < 0 ? left.startTime : next });
}

export function bridge(editor: EditorCore) {
  return {
    append,
    pause: () => editor.playback.pause(),
    rename: (name: string) => editor.project.renameProject({ id: projectId, name }),
    busy: () => importing || editor.project.getExportState().isExporting,
    dirty: () => saving() || editor.save.getIsDirty(),
    async flush() {
      if (this.busy()) throw Error(t('Wait for the import or export to finish'));
      await flush(editor);
    },
  };
}
