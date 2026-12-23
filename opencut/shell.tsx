// Only the editor is mounted. Project navigation stays in the parent canvas.
import { projectId } from './storage';
const router = { back: () => parent.postMessage('frame:close', location.origin) };
export const useRouter = () => router;
export const useParams = () => ({ project_id: projectId });
export default function Image({ fill, priority, unoptimized, style, ...props }) {
  return (
    <img
      {...props}
      style={{ ...(fill && { position: 'absolute', inset: 0, width: '100%', height: '100%' }), ...style }}
    />
  );
}
