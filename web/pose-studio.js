import { api, icon } from './ui.js';

// The ordered labels follow the pinned standalone Pose Studio catalog.
const labels = [
  '俯身触脚 · 侧面','拳击站姿','爬行 · 背面','爬行','分腿站立 · 侧面','分腿站立','蜷身 · 俯视','蜷身 · 背面',
  '直拳','跳跃','踢腿','跪姿前撑','跪姿后仰','分腿跪姿','跪姿 · 俯视','跪姿 · 侧面','跪姿',
  '仰卧屈膝','仰卧并膝','仰卧屈腿','仰卧交腿','仰卧展腿','仰卧肘撑','仰卧','坐姿后仰','交叉腿',
  '俯卧抬脚 · 侧面','俯卧抬腿 · 侧面','跪伏 · 侧面','俯卧','席地而坐','坐姿交腿','蹲姿前撑','蹲姿后仰',
  '蹲姿伸腿','分腿蹲姿','蹲姿 · 俯视','蹲姿 · 背面','蹲姿 · 侧面','蹲姿','站立叉腰','站立后仰',
  '站立前倾','单手叉腰','单腿站立','站姿 · 侧面','自然站立','行走 · 侧面','分腿站立 · 背面',
  '向前迈步','提膝 · 侧面','抬脚','侧坐','站姿 · 右侧','站姿 · 背面',
];

async function json(path) {
  const response = await fetch('/pose3d/' + path);
  if (!response.ok) throw Error('姿势资源加载失败，请检查网络后重新打开');
  return response.json();
}

function solve(worker) {
  return new Promise((resolve, reject) => {
    worker.onerror = () => reject(Error('无法加载 3D 引擎'));
    worker.onmessage = ({data}) => {
      if (data.type === 'error') return reject(Error('无法读取人偶模型'));
      if (data.type !== 'result') return;
      const {staticData, bonePositions, vertices, landmarks, landmarkIndices} = data;
      const bones = staticData.bones.map(({name, parent}, i) => {
        const headPos = Array.from(bonePositions.subarray(6*i, 6*i+3));
        const tailPos = Array.from(bonePositions.subarray(6*i+3, 6*i+6));
        return {name, parent: parent || null, headPos, tailPos,
          length: Math.hypot(...headPos.map((v,j) => v-tailPos[j]))};
      });
      resolve({...staticData, status: 'success', bones, vertices, landmarks, landmark_indices: landmarkIndices});
    };
    worker.postMessage({ type: 'solve', seq: 1, clientId: 1, params: {}, includeStatic: true });
  });
}

function center(viewer) {
  const { THREE, camera, orbit, boneList } = viewer;
  const box = new THREE.Box3();
  for (const bone of boneList) box.expandByPoint(bone.getWorldPosition(new THREE.Vector3()));
  if (box.isEmpty()) return;
  box.getCenter(orbit.target);
  const size = box.getSize(new THREE.Vector3());
  const distance = Math.max(size.x / camera.aspect, size.y, size.z) * .62 /
    Math.tan(camera.fov * Math.PI / 360) + size.z * .45;
  camera.position.copy(orbit.target).add(new THREE.Vector3(0, .06, 1).multiplyScalar(distance));
  orbit.update();
  viewer.requestRender();
}

export async function openPoseStudio(use, initialSize = '768x1024') {
  const modal = document.createElement('dialog');
  modal.className = 'pose-studio';
  modal.innerHTML = `
    <div class="ga-heading"><b>3D 姿势工作台</b><span class="spacer"></span>
      <button data-close aria-label="关闭工作台">${icon('X')}</button></div>
    <div class="ps-main">
      <section><input type="search" aria-label="搜索姿势" placeholder="搜索姿势，如 站立">
        <div class="ps-list"></div></section>
      <div class="ps-stage"><canvas aria-label="3D 人偶"></canvas><span role="status">正在载入人偶…</span></div>
    </div>
    <div class="ps-tools">
      <label><input type="checkbox" data-edit> 调整关节</label>
      <button data-reset>重置姿势</button><button data-center>居中</button>
      <select aria-label="姿势画幅">
        <option value="768x1024">竖幅 3∶4</option><option value="768x1280">竖幅 3∶5</option>
        <option value="1024x1024">方形 1∶1</option><option value="1280x768">横幅 5∶3</option>
        <option value="1280x720">横幅 16∶9</option>
      </select>
      <button class="primary" disabled>使用姿势</button></div>
    <small class="ga-muted">拖动空白处旋转 · 滚轮缩放 · 右键平移 · 开启关节后可调整动作</small>`;
  const q = s => modal.querySelector(s);
  const canvas = q('canvas'), stage = q('.ps-stage'), list = q('.ps-list');
  const size = q('select'), take = q('.primary'), edit = q('[data-edit]');
  const status = text => { q('[role=status]').textContent = text; };
  size.value = initialSize === '768x768' ? '1024x1024' : initialSize;
  if (!size.value) size.selectedIndex = 0;
  let worker, viewer, observer, current = -1, revision = 0;
  q('[data-close]').onclick = () => modal.close();
  modal.onclose = () => {
    revision++;
    worker?.terminate();
    observer?.disconnect();
    viewer?.dispose();
    modal.remove();
  };
  document.body.append(modal);
  modal.showModal();
  try {
    const [{ PoseViewerCore }, items] = await Promise.all([import('/pose3d/pose_studio/core.js'), json('catalog.json')]);
    if (!modal.open) return;
    viewer = new PoseViewerCore(canvas, {skinMode: 'dummy_white', enableTextureSkinning: true,
      enableMultiPass: true, showSkeletonHelper: false, showCaptureFrame: false,
      transparentBackground: false, syncMode: 'end'});
    await viewer.init();
    if (!modal.open) return;
    if (!viewer.initialized) throw Error('3D 引擎未能初始化');
    const { MOUSE } = viewer.THREE;
    viewer.orbit.mouseButtons = { LEFT: MOUSE.ROTATE, MIDDLE: MOUSE.DOLLY, RIGHT: MOUSE.PAN };
    viewer.orbit.enablePan = true;
    const dimensions = () => size.value.split('x').map(Number);
    function resize() {
      const [w,h] = dimensions();
      const scale = Math.min(stage.clientWidth/w, stage.clientHeight/h);
      canvas.style.width = Math.round(w*scale) + 'px';
      canvas.style.height = Math.round(h*scale) + 'px';
      viewer.resize(canvas.clientWidth, canvas.clientHeight);
    }
    resize();
    observer = new ResizeObserver(resize);
    observer.observe(stage);
    worker = new Worker('/pose3d/pose_studio/morph_worker.js', {type: 'module'});
    const mesh = await solve(worker);
    worker.terminate();
    if (!modal.open) return;
    viewer.loadData(mesh, true);
    viewer.setDirectionalSkydomeVisible(false);
    if (viewer.gridHelper) viewer.gridHelper.visible = false;
    if (viewer.skeletonHelper) viewer.skeletonHelper.visible = false;
    viewer.updateLights([{type: 'ambient', color: '#ffffff', intensity: .8},
      {type: 'directional', color: '#ffffff', intensity: 1.5, x: 3, y: 5, z: 4},
      {type: 'directional', color: '#ffffff', intensity: .55, x: -4, y: 1.5, z: -3}]);
    function controls() {
      viewer.setIKMode(edit.checked);
      viewer.setUseHandControlPopover(true);
      if (!edit.checked) {
        viewer.jointMarkers.forEach(m => { m.visible = false; });
        viewer.transform?.detach();
      }
      viewer.requestRender();
    }
    const title = i => labels[i] || items[i].name;
    async function choose(i) {
      if (i < 0) return;
      const ticket = ++revision;
      status('应用姿势…');
      take.disabled = true;
      try {
        const pose = await json('poses/' + i + '.json');
        if (!modal.open || ticket !== revision) return;
        viewer.setPose(pose, true);
        controls();
        center(viewer);
        current = i;
        for (const b of list.children) b.setAttribute('aria-pressed', Number(b.dataset.i) === i);
        take.disabled = false;
        status('');
      } catch (error) { if (ticket === revision) status(error.message); }
    }
    q('[type=search]').oninput = e => {
      const term = e.target.value.trim().toLowerCase();
      for (const b of list.children) b.hidden = !b.title.toLowerCase().includes(term);
    };
    items.forEach((item, i) => {
      const b = document.createElement('button');
      b.textContent = title(i);
      b.title = title(i) + ' · ' + item.name;
      b.dataset.i = i;
      b.onclick = () => choose(i);
      list.append(b);
    });
    edit.onchange = controls;
    q('[data-reset]').onclick = () => choose(current);
    q('[data-center]').onclick = () => center(viewer);
    size.onchange = () => { resize(); center(viewer); };
    take.onclick = async () => {
      modal.inert = true;
      try {
        const targetCanvas = document.createElement('canvas');
        const [w,h] = dimensions();
        if (!viewer.capture(w,h,1,[255,255,255],0,0,0,0,{viewport:true,targetCanvas}))
          throw Error('未能截取姿势，请重新打开工作台');
        const blob = await new Promise(resolve => targetCanvas.toBlob(resolve, 'image/png'));
        if (!blob) throw Error('无法导出姿势');
        const {id} = await api('/api/assets', new File([blob], 'pose.png', {type:'image/png'}));
        if (modal.open) { use(id, title(current)); modal.close(); }
      } catch (error) { status(error.message); }
      finally { modal.inert = false; }
    };
    const start = items.findIndex(item => item.name === 'Boxing Stance');
    await choose(Math.max(0, start));
  } catch (error) {
    status('无法启动工作台，请检查网络和浏览器 WebGL 支持。' + error.message);
  }
}
