// OpenCut still serializes its native scenes, timebase, tracks and settings.
// Only the backing store changes. Each iframe has exactly one Frame project.
import { storageService } from '@/services/storage/service';
import type { SerializedProject } from '@/services/storage/types';
import type { EditorCore } from '@/core';
import type { MediaAsset } from '@/media/types';

export const projectId = new URLSearchParams(location.search).get('project') || '';
if (!/^[0-9a-f]{32}$/.test(projectId)) throw Error('请从画布打开剪辑');
const prefix = '/p/' + projectId + '/';
const files = new WeakMap<File, string>();
type StoredAsset = Omit<MediaAsset, 'file' | 'url'> & { source: string; mime: string };
const media = new Map<string, StoredAsset>();
let revision = 0;
let documentData: SerializedProject;
let status = '读取工程…';
let failure = '';
let queue = Promise.resolve();
let pending = 0;
const listeners = new Set<() => void>();
export const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};
export const getStatus = () => failure || status;
function report(text: string) {
  status = text;
  listeners.forEach((fn) => fn());
}

function write(fn: () => Promise<void>) {
  pending++;
  report('保存中…');
  const job = queue.then(fn);
  queue = job
    .catch((e) => {
      failure = e.message || '保存失败';
    })
    .finally(() => {
      pending--;
      if (!pending) report('已保存至本地');
    });
  return job;
}

async function post(path: string, body: string | File) {
  const res = await fetch(prefix + path, {
    method: 'POST',
    headers: { 'X-Canvas': '1' },
    body,
    keepalive: typeof body === 'string' && new Blob([body]).size < 60000,
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error || '剪辑保存失败');
  return data;
}

async function persist() {
  const result = await post(
    'api/opencut',
    JSON.stringify({
      revision,
      project: documentData,
      media: [...media.values()],
    }),
  );
  revision = result.revision;
  failure = '';
}

export async function readFile(source: string, name: string, mime = 'video/mp4') {
  if (!/^(?:(video|enhanced)\/[a-f0-9]{32}\.mp4|opencut-media\/[a-f0-9]{64})$/.test(source))
    throw Error('无效媒体来源');
  const response = await fetch(prefix + source);
  if (!response.ok) throw Error('读取失败 · ' + name);
  const file = new File([await response.blob()], name, { type: mime });
  files.set(file, source);
  return file;
}

export const sourceFor = (file: File) => files.get(file);
export const saving = () => !!pending || !!failure;
export async function flush(editor: EditorCore) {
  if (editor.save.getIsDirty() || failure) await editor.save.flush();
  // Upstream may already be in saveNow with another edit queued behind it.
  const deadline = Date.now() + 30000;
  while (editor.save.getIsDirty() || pending) {
    if (Date.now() > deadline) throw Error(failure || '剪辑仍在保存中，请稍后重试');
    await new Promise((resolve) => setTimeout(resolve, 30));
  }
  if (failure) throw Error(failure);
}

export async function initialize(editor: EditorCore) {
  const res = await fetch(prefix + 'api/opencut');
  const data = await res.json();
  if (!res.ok) throw Error(data.error || '无法读取剪辑');
  revision = data.revision;
  documentData = data.project;
  const name = new URLSearchParams(location.search).get('name') || 'Frame';
  // Full project copies get a new canvas ID. File references are always relative.
  if (documentData) Object.assign(documentData.metadata, { id: projectId, name });
  for (const item of data.media) media.set(item.id, item);
  const restored = new Map<string, MediaAsset>();
  for (const item of media.values()) {
    const { source, mime, ...asset } = item;
    const file = await readFile(source, asset.name, mime);
    restored.set(item.id, { ...asset, file, url: URL.createObjectURL(file) });
  }
  Object.assign(storageService, {
    projectsAdapter: {
      get: async (id: string) => (id === projectId ? structuredClone(documentData) : null),
      set: ({ key, value }) =>
        write(async () => {
          if (key !== projectId) throw Error('项目不匹配');
          documentData = value;
          await persist();
        }),
      list: async () => [projectId],
      getAll: async () => [documentData],
    },
    loadAllMediaAssets: async () => [...restored.values()],
    loadMediaAsset: async ({ id }) => restored.get(id),
    saveMediaAsset: ({ mediaAsset }: { mediaAsset: MediaAsset }) =>
      write(async () => {
        const { file, url, ...meta } = mediaAsset;
        let source = files.get(file);
        if (!source) {
          const data = await post('api/opencut/media', file);
          source = String(data.source);
          files.set(file, source);
        }
        media.set(meta.id, { ...meta, source, mime: file.type });
        restored.set(meta.id, mediaAsset);
        await persist();
      }),
    deleteMediaAsset: ({ id }) =>
      write(async () => {
        restored.delete(id);
        media.delete(id);
        await persist();
      }),
  });
  if (!documentData) await editor.project.createNewProject({ name });
  report('已保存至本地');
}
