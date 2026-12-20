import React, { useEffect, useState } from 'react';
import { Copy, Check, RefreshCw, Terminal, Archive } from 'lucide-react';
import { api } from '../api';
import { fmtBytes } from '../format';

interface OverviewData {
  music_url: string;
  studio_url: string;
  navidrome_user: string;
  navidrome_online: boolean;
  scan: { scanning?: boolean; count?: number };
  library: {
    songs: number;
    albums: number;
    artists: number;
    playlists: number;
    total_bytes: number;
    plays: number;
    with_lyrics: number;
  };
}

interface MetricsData {
  cpu_percent: number;
  cpu_count: number;
  load: number[];
  ram_used: number;
  ram_total: number;
  ram_percent: number;
  disk_used: number;
  disk_total: number;
  disk_free: number;
  storage_breakdown: {
    music: number;
    artwork: number;
    trash: number;
    data_and_backups: number;
  };
}

interface ContainerItem {
  name: string;
  state: string;
  status: string;
}

interface Props {
  onOpenLogs: (name: string) => void;
}

export function OverviewView({ onOpenLogs }: Props) {
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [metrics, setMetrics] = useState<MetricsData | null>(null);
  const [containers, setContainers] = useState<ContainerItem[]>([]);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const load = async () => {
    try {
      const [ov, mt, ct] = await Promise.all([
        api<OverviewData>('/api/overview'),
        api<MetricsData>('/api/system/metrics'),
        api<{ items: ContainerItem[] }>('/api/system/containers'),
      ]);
      setOverview(ov);
      setMetrics(mt);
      setContainers(ct.items || []);
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  useEffect(() => {
    load();
    const id = window.setInterval(load, 10000);
    return () => window.clearInterval(id);
  }, []);

  const handleScan = async () => {
    setBusy('scan');
    setNotice(null);
    try {
      await api('/api/library/scan', { method: 'POST' });
      setNotice({ kind: 'ok', text: 'Navidrome library scan started.' });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const handleBackup = async () => {
    setBusy('backup');
    setNotice(null);
    try {
      const res = await api<{ filename: string; bytes: number }>('/api/backups/run', { method: 'POST' });
      setNotice({ kind: 'ok', text: `Snapshot saved: ${res.filename} (${fmtBytes(res.bytes)})` });
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const handleRestart = async (name: string) => {
    setBusy(`restart:${name}`);
    setNotice(null);
    try {
      await api(`/api/system/containers/${name}/restart`, { method: 'POST' });
      setNotice({ kind: 'ok', text: `Restarted ${name}.` });
      window.setTimeout(load, 1500);
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const copyUrl = async () => {
    if (!overview) return;
    await navigator.clipboard.writeText(overview.music_url);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const diskPct = metrics ? (metrics.disk_used / Math.max(1, metrics.disk_total)) * 100 : 0;

  return (
    <div className="page-wrap">
      <div className="page-head">
        <div>
          <h1 className="page-title">Overview</h1>
          <p className="page-sub">
            {overview ? overview.music_url : 'Oracle Cloud · eu-marseille-1'}
          </p>
        </div>
        <div className="actions-row">
          <button className="btn" onClick={copyUrl} disabled={!overview}>
            {copied ? <Check size={14} /> : <Copy size={14} />}
            {copied ? 'Copied URL' : 'Copy iOS URL'}
          </button>
          <button className="btn" onClick={handleBackup} disabled={busy === 'backup'}>
            <Archive size={14} />
            {busy === 'backup' ? 'Saving…' : 'Snapshot'}
          </button>
          <button className="btn btn-primary" onClick={handleScan} disabled={busy === 'scan'}>
            <RefreshCw size={14} />
            {overview?.scan?.scanning ? 'Scanning…' : 'Scan Library'}
          </button>
        </div>
      </div>

      {notice && (
        <div className={`notice-bar ${notice.kind}`}>
          <span>{notice.text}</span>
          <button className="btn btn-quiet btn-sm" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      <div className="metrics-grid">
        <div className="metric-cell">
          <div className="metric-label">Library</div>
          <div className="metric-value mono">{overview?.library.songs ?? '—'}</div>
          <div className="metric-note mono">
            {overview
              ? `${overview.library.albums} albums · ${overview.library.playlists} playlists`
              : 'Loading…'}
          </div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">CPU Load</div>
          <div className="metric-value mono">
            {metrics ? `${Math.round(metrics.cpu_percent)}%` : '—'}
          </div>
          <div className="metric-note mono">
            {metrics ? `${metrics.cpu_count} cores · ${metrics.load[0]} 1m` : '—'}
          </div>
          <div className="bar-track">
            <div className="bar-fill neutral" style={{ width: `${Math.min(100, metrics?.cpu_percent || 0)}%` }} />
          </div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Memory</div>
          <div className="metric-value mono">
            {metrics ? fmtBytes(metrics.ram_used) : '—'}
          </div>
          <div className="metric-note mono">
            {metrics ? `of ${fmtBytes(metrics.ram_total)} (${Math.round(metrics.ram_percent)}%)` : '—'}
          </div>
          <div className="bar-track">
            <div className="bar-fill neutral" style={{ width: `${Math.min(100, metrics?.ram_percent || 0)}%` }} />
          </div>
        </div>
        <div className="metric-cell">
          <div className="metric-label">Storage</div>
          <div className="metric-value mono">
            {metrics ? fmtBytes(metrics.disk_used) : '—'}
          </div>
          <div className="metric-note mono">
            {metrics ? `${fmtBytes(metrics.disk_free)} free` : '—'}
          </div>
          <div className="bar-track">
            <div className="bar-fill" style={{ width: `${Math.min(100, diskPct)}%` }} />
          </div>
        </div>
      </div>

      <div className="section">
        <div className="section-head">
          <h2 className="section-title">Services</h2>
          <button className="btn btn-quiet btn-sm" onClick={load}>
            Refresh
          </button>
        </div>
        <div className="list-surface">
          {containers.length === 0 ? (
            <div className="empty-state">Checking container status…</div>
          ) : (
            containers.map((c) => {
              const ok = c.state === 'running';
              return (
                <div className="list-row" key={c.name}>
                  <div className="row-main">
                    <span className={`status-dot ${ok ? 'ok' : c.state === 'missing' ? 'warn' : 'err'}`} />
                    <div className="row-text">
                      <div className="row-title mono">{c.name}</div>
                      <div className="row-meta">{c.status || c.state}</div>
                    </div>
                  </div>
                  <div className="actions-row">
                    <button className="btn btn-quiet btn-sm" onClick={() => onOpenLogs(c.name)}>
                      <Terminal size={13} />
                      Logs
                    </button>
                    <button
                      className="btn btn-sm"
                      onClick={() => handleRestart(c.name)}
                      disabled={busy === `restart:${c.name}`}
                    >
                      Restart
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {metrics && (
        <div className="section">
          <div className="section-head">
            <h2 className="section-title">Volume Breakdown</h2>
          </div>
          <div className="kv-row">
            <span className="kv-key">Audio Library (/music)</span>
            <span className="kv-val mono">{fmtBytes(metrics.storage_breakdown.music)}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Animated Artwork (.orfeo-artwork)</span>
            <span className="kv-val mono">{fmtBytes(metrics.storage_breakdown.artwork)}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Databases & Snapshots</span>
            <span className="kv-val mono">{fmtBytes(metrics.storage_breakdown.data_and_backups)}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Reversible Trash (.trash)</span>
            <span className="kv-val mono">{fmtBytes(metrics.storage_breakdown.trash)}</span>
          </div>
        </div>
      )}
    </div>
  );
}
