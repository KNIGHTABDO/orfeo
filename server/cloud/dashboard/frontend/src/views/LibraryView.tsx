import React, { useEffect, useState } from 'react';
import { api } from '../api';
import { fmtBytes, fmtDuration } from '../format';

interface SongRow {
  id: string;
  title: string;
  artist: string;
  album: string;
  duration: number;
  suffix: string;
  bit_rate: number;
  size: number;
  has_lyrics: number;
  play_count: number;
}

interface PlaylistRow {
  id: string;
  name: string;
  song_count: number;
  duration: number;
}

export function LibraryView() {
  const [tab, setTab] = useState<'songs' | 'playlists'>('songs');
  const [q, setQ] = useState('');
  const [songs, setSongs] = useState<SongRow[]>([]);
  const [total, setTotal] = useState(0);
  const [playlists, setPlaylists] = useState<PlaylistRow[]>([]);

  useEffect(() => {
    const qs = new URLSearchParams({ q, limit: '150' });
    api<{ items: SongRow[]; total: number }>(`/api/library/songs?${qs}`)
      .then((d) => {
        setSongs(d.items || []);
        setTotal(d.total || 0);
      })
      .catch(() => {});
  }, [q]);

  useEffect(() => {
    api<{ items: PlaylistRow[] }>('/api/library/playlists')
      .then((d) => setPlaylists(d.items || []))
      .catch(() => {});
  }, []);

  return (
    <div className="page-wrap">
      <div className="page-head">
        <div>
          <h1 className="page-title">Library</h1>
          <p className="page-sub mono">
            {total} songs · {playlists.length} playlists
          </p>
        </div>
      </div>

      <div className="tabs-row">
        <button className={`tab-btn ${tab === 'songs' ? 'active' : ''}`} onClick={() => setTab('songs')}>
          Songs
        </button>
        <button className={`tab-btn ${tab === 'playlists' ? 'active' : ''}`} onClick={() => setTab('playlists')}>
          Playlists
        </button>
      </div>

      {tab === 'songs' ? (
        <>
          <div style={{ marginBottom: 16 }}>
            <input
              className="input"
              placeholder="Search title, artist, album, or path…"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Track</th>
                  <th>Album</th>
                  <th>Format</th>
                  <th>Duration</th>
                  <th>Plays</th>
                  <th>Size</th>
                </tr>
              </thead>
              <tbody>
                {songs.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="empty-state">
                      No indexed songs yet.
                    </td>
                  </tr>
                ) : (
                  songs.map((s) => (
                    <tr key={s.id}>
                      <td>
                        <div className="row-title truncate">{s.title}</div>
                        <div className="row-meta truncate">{s.artist}</div>
                      </td>
                      <td className="truncate" style={{ color: 'var(--text-2)' }}>
                        {s.album}
                      </td>
                      <td className="mono" style={{ color: 'var(--text-2)' }}>
                        {s.suffix} {s.bit_rate ? `${s.bit_rate}k` : ''}
                      </td>
                      <td className="mono">{fmtDuration(s.duration)}</td>
                      <td className="mono">{s.play_count || 0}</td>
                      <td className="mono" style={{ color: 'var(--text-2)' }}>
                        {fmtBytes(s.size)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <div className="list-surface">
          {playlists.length === 0 ? (
            <div className="empty-state">No playlists yet. Use Recovery → Sync Playlists & Plays.</div>
          ) : (
            playlists.map((p) => (
              <div className="list-row" key={p.id}>
                <div className="row-text">
                  <div className="row-title">{p.name}</div>
                  <div className="row-meta mono">
                    {p.song_count} tracks · {fmtDuration(p.duration)}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
