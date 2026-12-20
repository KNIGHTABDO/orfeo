import React, { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { api } from '../api';

interface Props {
  container: string | null;
  onClose: () => void;
}

export function LogsDrawer({ container, onClose }: Props) {
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!container) return;
    let alive = true;
    setLoading(true);
    setError(null);
    api<{ lines: string[] }>(`/api/system/containers/${container}/logs?tail=200`)
      .then((d) => {
        if (alive) setLines(d.lines || []);
      })
      .catch((e: Error) => {
        if (alive) setError(e.message);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      alive = false;
      window.removeEventListener('keydown', onKey);
    };
  }, [container, onClose]);

  if (!container) return null;

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div className="drawer-panel" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={`${container} logs`}>
        <div className="drawer-head">
          <div>
            <div className="row-title mono">{container}</div>
            <div className="row-meta">Recent container output</div>
          </div>
          <button className="btn btn-quiet btn-sm" onClick={onClose} aria-label="Close logs">
            <X size={16} />
          </button>
        </div>
        <pre className="log-body">
          {loading
            ? 'Loading logs…'
            : error
            ? `Failed to read logs: ${error}`
            : lines.length
            ? lines.join('\n')
            : 'No log output yet.'}
        </pre>
      </div>
    </div>
  );
}
