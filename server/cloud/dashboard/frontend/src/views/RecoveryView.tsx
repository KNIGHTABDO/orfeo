import React, { useEffect, useState } from 'react';
import { Play, Pause, RefreshCw, Database } from 'lucide-react';
import { api } from '../api';
import { fmtDuration } from '../format';

interface RecoveryItem {
  song_id: string;
  title: string;
  artist: string;
  album: string;
  duration: number;
  suffix: string;
  tier: string;
  status: string;
  matched_title: string | null;
  matched_duration: number | null;
  error: string | null;
}

interface RecoveryStatus {
  total: number;
  counts: Record<string, number>;
  running: boolean;
  paused_reason: string | null;
  has_cookies: boolean;
  items: RecoveryItem[];
}

export function RecoveryView() {
  const [data, setData] = useState<RecoveryStatus | null>(null);
  const [filter, setFilter] = useState<'all' | 'pending' | 'failed' | 'restored'>('all');
  const [search, setSearch] = useState('');
  const [overrideUrl, setOverrideUrl] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err' | 'warn'; text: string } | null>(null);

  const load = async (f = filter, q = search) => {
    try {
      const qs = new URLSearchParams({ filter: f, q, limit: '200' });
      const res = await api<RecoveryStatus>(`/api/recovery/status?${qs}`);
      setData(res);
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  useEffect(() => {
    load(filter, search);
    const id = window.setInterval(() => load(filter, search), 5000);
    return () => window.clearInterval(id);
  }, [filter, search]);

  const start = async (retryFailed = false) => {
    setBusy('start');
    setNotice(null);
    try {
      await api('/api/recovery/start', {
        method: 'POST',
        body: JSON.stringify({ retry_failed: retryFailed }),
      });
      setNotice({ kind: 'ok', text: 'Cloud recovery batch started.' });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const pause = async () => {
    await api('/api/recovery/pause', { method: 'POST' });
    setNotice({ kind: 'warn', text: 'Pausing after current track…' });
    await load();
  };

  const syncNavidrome = async () => {
    const question =
      'Restore playlists and plays from the old phone data?\n\nMissing playlists are created and missing songs are added. Nothing is removed. Songs you took out of a playlist yourself come back.';
    if (!window.confirm(question)) return;
    setBusy('sync');
    setNotice(null);
    try {
      const res = await api<{
        matched_songs: number;
        total_old_songs: number;
        playlists_created: number;
        playlists_updated: number;
        playlists_failed: string[];
        plays_restored: number;
      }>('/api/recovery/sync-navidrome', { method: 'POST' });
      const failed = res.playlists_failed.length ? ` Could not change: ${res.playlists_failed.join(', ')}.` : '';
      setNotice({
        kind: failed ? 'warn' : 'ok',
        text: `Synced ${res.matched_songs}/${res.total_old_songs} tracks, ${res.playlists_created + res.playlists_updated} playlists, and ${res.plays_restored} plays.${failed}`,
      });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const retryOne = async (sid: string) => {
    setBusy(`one:${sid}`);
    setNotice(null);
    try {
      await api(`/api/recovery/items/${sid}/retry`, {
        method: 'POST',
        body: JSON.stringify({ custom_url: overrideUrl[sid] || '' }),
      });
      setNotice({ kind: 'ok', text: 'Track recovered.' });
      await load();
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const restoredCount = (data?.counts.restored_local || 0) + (data?.counts.recovered_yt || 0);
  const failedCount = data?.counts.failed || 0;
  const pendingCount = (data?.counts.pending || 0) + (data?.counts.downloading || 0);
  const total = data?.total || 0;
  const pct = total ? (restoredCount / total) * 100 : 0;

  return (
    <div className="page-wrap">
      <div className="page-head">
        <div>
          <h1 className="page-title">Recovery</h1>
          <p className="page-sub mono">
            {restoredCount} / {total} tracks restored ({pct.toFixed(0)}%)
          </p>
        </div>
        <div className="actions-row">
          <button className="btn" onClick={syncNavidrome} disabled={busy === 'sync' || total === 0}>
            <Database size={14} />
            {busy === 'sync' ? 'Syncing…' : 'Sync Playlists & Plays'}
          </button>
          {data?.running ? (
            <button className="btn" onClick={pause}>
              <Pause size={14} />
              Pause
            </button>
          ) : (
            <button
              className="btn btn-primary"
              onClick={() => start(failedCount > 0 && pendingCount === 0)}
              disabled={busy === 'start' || (pendingCount === 0 && failedCount === 0)}
            >
              <Play size={14} />
              {failedCount > 0 && pendingCount === 0 ? 'Retry Failed' : 'Start Recovery'}
            </button>
          )}
        </div>
      </div>

      <div className="bar-track" style={{ marginTop: -12, marginBottom: 24, height: 4 }}>
        <div className="bar-fill" style={{ width: `${pct}%` }} />
      </div>

      {data?.paused_reason && (
        <div className="notice-bar warn">
          <span>{data.paused_reason}</span>
        </div>
      )}

      {notice && (
        <div className={`notice-bar ${notice.kind}`}>
          <span>{notice.text}</span>
          <button className="btn btn-quiet btn-sm" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      <div className="tabs-row">
        {(
          [
            ['all', `All (${total})`],
            ['restored', `Restored (${restoredCount})`],
            ['pending', `Pending (${pendingCount})`],
            ['failed', `Failed (${failedCount})`],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            className={`tab-btn ${filter === key ? 'active' : ''}`}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      <div style={{ marginBottom: 16 }}>
        <input
          className="input"
          placeholder="Filter by title, artist, or album…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      <div className="list-surface">
        {!data || data.items.length === 0 ? (
          <div className="empty-state">No tracks match this filter.</div>
        ) : (
          data.items.map((item) => {
            const dot =
              item.status === 'restored_local' || item.status === 'recovered_yt'
                ? 'ok'
                : item.status === 'failed'
                ? 'err'
                : item.status === 'downloading'
                ? 'warn'
                : '';
            const needsAction = item.status === 'failed' || item.status === 'pending';
            return (
              <div className="list-row" key={item.song_id} style={{ flexWrap: 'wrap' }}>
                <div className="row-main">
                  <span className={`status-dot ${dot}`} />
                  <div className="row-text">
                    <div className="row-title">
                      {item.artist} — {item.title}
                    </div>
                    <div className="row-meta mono">
                      {item.status.replace('_', ' ')} · {fmtDuration(item.duration)}
                      {item.error ? ` · ${item.error.slice(0, 90)}` : ''}
                    </div>
                  </div>
                </div>
                {needsAction && (
                  <div className="actions-row">
                    <input
                      className="input"
                      style={{ width: 190, minHeight: 30, fontSize: 12 }}
                      placeholder="Custom YouTube URL"
                      value={overrideUrl[item.song_id] || ''}
                      onChange={(e) =>
                        setOverrideUrl((prev) => ({ ...prev, [item.song_id]: e.target.value }))
                      }
                    />
                    <button
                      className="btn btn-sm"
                      disabled={busy === `one:${item.song_id}`}
                      onClick={() => retryOne(item.song_id)}
                    >
                      <RefreshCw size={12} />
                      Fetch
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
