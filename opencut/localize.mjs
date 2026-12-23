// Build-time adapter for the pinned Classic sources extracted by build.py.
// Instrument presentation strings in the original React components. Never walk
// or rewrite the rendered DOM, editable fields, media names or project JSON.
import { parse } from '@babel/parser';
import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { dirname, relative } from 'node:path';

const catalog = JSON.parse(readFileSync('zh-CN.json', 'utf8'));
for (const [key, value] of Object.entries(catalog)) {
  const slots = (s) => (s.match(/\{\d+\}/g) || []).sort().join(',');
  if (!value.trim() || slots(key) !== slots(value)) throw Error('Invalid translation: ' + key);
}

// Some labels assemble a sentence out of separate JSX children. Keep each
// sentence together so the translation can put its placeholders in any order.
const edits = {
  'components/editor/panels/assets/draggable-item.tsx': [
    ['title={tooltipText}', 'aria-label="Add to timeline" title={tooltipText}'],
  ],
  'components/editor/export-button.tsx': [[/\n(\s*)Export\n/, '\n$1Start export\n']],
  'components/theme-toggle.tsx': [['? "Light" : "Dark"', '? "Light mode" : "Dark mode"']],
  'components/editor/panels/assets/views/assets.tsx': [
    [
      /Sort by \{sortBy\} \(\s*\{sortOrder === "asc" \? "ascending" : "descending"\}\)/,
      '{ui("Sort by {0} ({1})", ui(({name:"Name", type:"Type", size:"File size", duration:"Duration"})[sortBy]), ui(sortOrder === "asc" ? "Ascending" : "Descending"))}',
    ],
  ],
  'components/editor/panels/properties/index.tsx': [
    [
      '{selectedElements.length} elements selected.0',
      '{ui("{0} elements selected", selectedElements.length)}',
    ],
  ],
  'components/editor/scenes-view.tsx': [
    ['Delete ({selectedScenes.size})', '{ui("Delete ({0})", selectedScenes.size)}'],
    [
      /Are you sure you want to delete \{count\} scene\s*\{count === 1 \? "" : "s"\}\? This action cannot be undone\./,
      '{ui("Delete {0} scenes? This cannot be undone.", count)}',
    ],
    ['{scene.name}', '{scene.isMain && scene.name === "Main scene" ? ui(scene.name) : scene.name}'],
  ],
  'sounds/components/assets-view.tsx': [
    // The local build has no online sound-search endpoint.
    [
      '<SoundEffectsView />',
      '<p className="text-muted-foreground text-sm">The online sound library is offline. Use Background music or import an audio file from Assets.</p>',
    ],
    [
      /\{savedSounds.length\} saved\{" "\}\s*\{savedSounds.length === 1 \? "sound" : "sounds"\}/,
      '{savedSounds.length === 1 ? ui("1 saved sound") : ui("{0} saved sounds", savedSounds.length)}',
    ],
    [
      /This will permanently remove all \{savedSounds.length\} saved\s*sounds from your collection. This action cannot be undone\./,
      '{ui("Remove all {0} saved sounds? This cannot be undone.", savedSounds.length)}',
    ],
  ],
  'stickers/components/assets-view.tsx': [
    ['{searchResults.total} results', '{ui("{0} results", searchResults.total)}'],
    ['{label}', '{ui(label)}'],
    [
      'const displayName = item.name;',
      'const displayName = item.provider === "flags" ? uiName("region", item.metadata?.code, item.name) : ui(item.name);',
    ],
    // The drag payload must retain the original asset name.
    [/name: displayName,/g, 'name: item.name,'],
  ],
  'subtitles/components/assets-view.tsx': [
    ['{language.name}', '{uiName("language", language.code, language.name)}'],
  ],
  'text/components/assets-view.tsx': [
    [
      'raw: DEFAULTS.text.element,',
      'raw: { ...DEFAULTS.text.element, params: { ...DEFAULTS.text.element.params, content: ui("Default text") } },',
    ],
    ['content: "Default text",', 'content: ui("Default text"),'],
  ],
  'actions/components/shortcuts-dialog.tsx': [
    [/{category}(\s*<\/h3>)/, '{ui(category)}$1'],
    ['{keyPart}', '{ui(keyPart)}'],
  ],
  'components/editor/panels/assets/views/settings/background.tsx': [
    ['const canvasRef = useRef', 'useUiLocale(); const canvasRef = useRef'],
    ['return useMemo(', 'const locale = useUiLocale(); return useMemo('],
    ['[\n\t\t\t\tbackgrounds,', '[locale,\n\t\t\t\tbackgrounds,'],
  ],
  'timeline/components/timeline-element.tsx': [
    [
      '`${isLeft ? "Left" : "Right"} resize handle`',
      'isLeft ? "Left resize handle" : "Right resize handle"',
    ],
    [
      '`Delete ${elementType === "text" ? "text" : "clip"}`',
      'elementType === "text" ? "Delete text" : "Delete clip"',
    ],
    ['{sourceAudioLabel}', '{ui(sourceAudioLabel)}'],
    // Only built-in effect, sticker and shape labels use this header.
    [
      /<span className="truncate text-xs text-white">\{element.name\}/g,
      '<span className="truncate text-xs text-white">{ui(element.name)}',
    ],
  ],
  'timeline/components/timeline-toolbar.tsx': [
    [
      '{currentScene?.name || "No Scene"}',
      '{currentScene?.isMain && currentScene.name === "Main scene" ? ui(currentScene.name) : currentScene?.name || "No Scene"}',
    ],
    ['<SplitButtonRight onClick=', '<SplitButtonRight aria-label="Scenes" onClick='],
    ['variant={isActive ?', 'aria-label={ui(tooltip)} variant={isActive ?'],
    ['{tooltip}</TooltipContent>', '{ui(tooltip)}</TooltipContent>'],
    [
      'onClick={() => onZoom({ direction: "out" })}',
      'aria-label="Zoom out" onClick={() => onZoom({ direction: "out" })}',
    ],
    [
      'onClick={() => onZoom({ direction: "in" })}',
      'aria-label="Zoom in" onClick={() => onZoom({ direction: "in" })}',
    ],
  ],
  'timeline/components/index.tsx': [
    ['{getPropertyLabel(row.propertyPath)}', '{ui(getPropertyLabel(row.propertyPath))}'],
  ],
  'preview/components/toolbar.tsx': [
    ['onClick={onToggleFullscreen}', 'aria-label="Full screen" onClick={onToggleFullscreen}'],
    [
      'onClick={() => invokeAction("toggle-play")}',
      'aria-label={isPlaying ? "Pause" : "Play"} onClick={() => invokeAction("toggle-play")}',
    ],
  ],
  'components/ui/font-picker.tsx': [['?.label.toLowerCase()', '?.label']],
};

// Only wrap these known labels at their read sites. Registry entries are
// shared with the engine, which needs stable IDs, enum values and parameters.
const labels = new Set([
  'tab.label',
  'param.label',
  'option.label',
  'section.title',
  'blur.label',
  'shortcut.description',
  'definition.name',
  'effect.name',
  'component.label',
  'overlayControl.label',
  'guide.label',
  'diagnostic.message',
  'preset.label',
]);
const attributes = new Set([
  'title',
  'aria-label',
  'placeholder',
  'tooltip',
  'tooltipText',
  'label',
  'alt',
  'name',
]);
const extra = new Set([
  'app/editor/[project_id]/page.tsx',
  'project/components/migration-dialog.tsx',
  'media/upload-toast.ts',
  'media/processing.ts',
  'media/mediabunny.ts',
  'subtitles/ass.ts',
  'subtitles/parse.ts',
  'sounds/sounds-store.ts',
  'sounds/use-sound-search.ts',
  'timeline/components/graph-editor/session.ts',
  'timeline/components/graph-editor/use-controller.ts',
]);
const has = (key) => Object.hasOwn(catalog, key);
const uiFiles = readdirSync('src', { recursive: true }).filter(
  (file) =>
    extra.has(file) ||
    (file.endsWith('.tsx') &&
      /^(actions|components|effects|graphics|guides|masks|preview|selection|sounds|speed|stickers|subtitles|text|timeline)\//.test(
        file,
      ) &&
      !/^components\/(editor\/(onboarding|editor-header|mobile-gate)|landing|icons|header|footer|gitHub)/.test(
        file,
      )),
);
const missing = new Set();
function localize(file) {
  const path = 'src/' + file;
  let source = readFileSync(path, 'utf8').replaceAll('\r\n', '\n');
  for (const [from, to] of edits[file] || []) {
    const next = source.replace(from, to);
    if (next === source) throw Error('OpenCut source changed: ' + file + ' ' + from);
    source = next;
  }
  const ast = parse(source, {
    sourceType: 'module',
    plugins: file.endsWith('tsx') ? ['typescript', 'jsx'] : ['typescript'],
  });
  const changes = [];
  const raw = (node) => source.slice(node.start, node.end);
  const patch = (node, value) => changes.push({ start: node.start, end: node.end, value });
  function visit(node, parent) {
    if (!node?.type || node.type.startsWith('TSLiteral')) return;
    if (node.type === 'CallExpression' && node.callee.name === 'ui') return;
    if (node.type === 'JSXExpressionContainer') {
      const value = raw(node.expression);
      const display = parent.type !== 'JSXAttribute' || attributes.has(parent.name.name);
      if (display && (labels.has(value) || (value === 'error' && /export-button|subtitles/.test(file)))) {
        return patch(node, '{ui(' + value + ')}');
      }
    }
    if (node.type === 'JSXText') {
      const key = node.value.trim().replace(/\s+/g, ' ');
      if (has(key)) return patch(node, '{ui(' + JSON.stringify(key) + ')}');
      if (/[a-zA-Z]{2}/.test(key) && !['HEX', 'RGB', 'HSL', 'HSV'].includes(key))
        missing.add(file + ' ' + key);
    }
    if (node.type === 'StringLiteral') {
      const key = node.value;
      const attr = parent.type === 'JSXAttribute' && attributes.has(parent.name.name);
      if (attr && has(key)) return patch(node, '{ui(' + raw(node) + ')}');
      if (attr && /[A-Z][a-z]/.test(key)) missing.add(file + ' ' + key);
      // Never translate program identifiers, label registries or comparison operands.
      const expression = [
        'ConditionalExpression',
        'LogicalExpression',
        'JSXExpressionContainer',
        'ReturnStatement',
        'NewExpression',
        'CallExpression',
        'ArrayExpression',
        'VariableDeclarator',
      ].includes(parent.type);
      if (
        has(key) &&
        (/^[A-Z]/.test(key) || key.startsWith('media asset')) &&
        (expression ||
          (parent.type === 'ObjectProperty' &&
            ['step', 'message', 'error', 'description'].includes(parent.key.name)))
      ) {
        return patch(node, 'ui(' + raw(node) + ')');
      }
    }
    if (node.type === 'TemplateLiteral') {
      const key = node.quasis.map((part, i) => (i ? '{' + (i - 1) + '}' : '') + part.value.cooked).join('');
      if (has(key)) {
        const args = node.expressions.map((expr) => {
          const value = raw(expr);
          if (value === 'param.label.toLowerCase()') return 'ui(param.label)';
          if (value === 'categoryLabel.toLowerCase()') return 'ui(categoryLabel)';
          return labels.has(value) || ['track.name', 'activeTabLabel'].includes(value)
            ? 'ui(' + value + ')'
            : value;
        });
        return patch(node, 'ui(' + [JSON.stringify(key), ...args].join(', ') + ')');
      }
    }
    for (const child of Object.values(node)) {
      if (Array.isArray(child)) child.forEach((item) => visit(item, node));
      else if (child?.type) visit(child, node);
    }
  }
  visit(ast.program);
  for (const { start, end, value } of changes.sort((a, b) => b.start - a.start))
    source = source.slice(0, start) + value + source.slice(end);
  if (changes.length || edits[file]) {
    const module = relative(dirname(path), 'i18n');
    writeFileSync(
      path,
      'import { t as ui, displayName as uiName, useLocale as useUiLocale } from "' +
        module +
        '";\n' +
        source,
    );
  }
}

for (const file of uiFiles) localize(file);
for (const file of Object.keys(edits))
  if (!uiFiles.includes(file)) throw Error('Missing OpenCut file: ' + file);
if (missing.size) console.warn('Untranslated OpenCut text:', [...missing]);
