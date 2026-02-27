import React, { useState } from 'react'

export default function RunForm({ onSubmit }) {
  const [target, setTarget] = useState('')
  const [refs, setRefs] = useState([''])
  const [intent, setIntent] = useState('')
  const [githubPat, setGithubPat] = useState('')
  const [showPat, setShowPat] = useState(false)

  function addRef() {
    if (refs.length < 3) setRefs([...refs, ''])
  }

  function updateRef(i, val) {
    const next = [...refs]
    next[i] = val
    setRefs(next)
  }

  function removeRef(i) {
    if (refs.length > 1) setRefs(refs.filter((_, idx) => idx !== i))
  }

  function handleSubmit(e) {
    e.preventDefault()
    const validRefs = refs.filter(r => r.trim())
    if (target.trim() && validRefs.length > 0) {
      onSubmit({
        target: target.trim(),
        refs: validRefs,
        intent: intent.trim() || null,
        github_pat: githubPat.trim() || null,
      })
    }
  }

  return (
    <div style={{ maxWidth: 560, margin: '0 auto', padding: '40px 0' }}>
      <div style={{ textAlign: 'center', marginBottom: 40 }}>
        <h2 style={{ fontSize: 24, fontWeight: 700, marginBottom: 8 }}>
          <span className="gradient-text">Start a Debate</span>
        </h2>
        <p style={{ color: '#484f58', fontSize: 14 }}>
          Compare your target repo against 1–3 reference repos to discover feature gaps.
        </p>
      </div>

      <form onSubmit={handleSubmit}>
        <div style={{ marginBottom: 20 }}>
          <label style={labelStyle}>Target Repository</label>
          <input
            value={target} onChange={e => setTarget(e.target.value)}
            placeholder="https://github.com/you/your-repo or /path/to/local"
            style={inputStyle}
          />
        </div>

        <div style={{ marginBottom: 20 }}>
          <label style={labelStyle}>Reference Repositories</label>
          {refs.map((ref, i) => (
            <div key={i} style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
              <input
                value={ref} onChange={e => updateRef(i, e.target.value)}
                placeholder={`https://github.com/org/repo${i + 1}`}
                style={{ ...inputStyle, flex: 1 }}
              />
              {refs.length > 1 && (
                <button type="button" onClick={() => removeRef(i)} style={{
                  width: 36, borderRadius: 8, border: '1px solid #1b1f27', background: '#111518',
                  color: '#484f58', cursor: 'pointer', fontSize: 14,
                  transition: 'color 0.15s ease',
                }}
                  onMouseOver={e => e.currentTarget.style.color = '#f85149'}
                  onMouseOut={e => e.currentTarget.style.color = '#484f58'}
                >✕</button>
              )}
            </div>
          ))}
          {refs.length < 3 && (
            <button type="button" onClick={addRef} style={{
              padding: '6px 14px', borderRadius: 6, border: '1px dashed #30363d',
              background: 'transparent', color: '#484f58', cursor: 'pointer', fontSize: 12,
              transition: 'all 0.15s ease',
            }}
              onMouseOver={e => { e.currentTarget.style.borderColor = '#58a6ff'; e.currentTarget.style.color = '#58a6ff' }}
              onMouseOut={e => { e.currentTarget.style.borderColor = '#30363d'; e.currentTarget.style.color = '#484f58' }}
            >+ Add Reference</button>
          )}
        </div>

        <div style={{ marginBottom: 20 }}>
          <label style={labelStyle}>Intent Hint <span style={{ color: '#484f58', fontWeight: 400 }}>(optional)</span></label>
          <input
            value={intent} onChange={e => setIntent(e.target.value)}
            placeholder="e.g., focus on streaming and observability"
            style={inputStyle}
          />
        </div>

        <div style={{ marginBottom: 28 }}>
          <label style={labelStyle}>
            GitHub PAT <span style={{ color: '#484f58', fontWeight: 400 }}>(optional — for private repos)</span>
          </label>
          <div style={{ display: 'flex', gap: 8 }}>
            <input
              value={githubPat}
              onChange={e => setGithubPat(e.target.value)}
              type={showPat ? 'text' : 'password'}
              placeholder="ghp_xxxxxxxxxxxxxxxxxxxx"
              autoComplete="off"
              style={{ ...inputStyle, flex: 1, fontFamily: githubPat ? 'monospace' : 'inherit' }}
            />
            <button type="button" onClick={() => setShowPat(!showPat)} style={{
              width: 40, borderRadius: 8, border: '1px solid #1b1f27', background: '#111518',
              color: '#484f58', cursor: 'pointer', fontSize: 13,
              transition: 'color 0.15s ease',
            }}
              onMouseOver={e => e.currentTarget.style.color = '#e1e4e8'}
              onMouseOut={e => e.currentTarget.style.color = '#484f58'}
              title={showPat ? 'Hide token' : 'Show token'}
            >{showPat ? '🙈' : '👁'}</button>
          </div>
          <p style={{ margin: '6px 0 0', fontSize: 11, color: '#484f58' }}>
            Only sent to your local backend — never logged or saved to disk.
            Only used for github.com URLs.
          </p>
        </div>

        <button type="submit" style={{
          width: '100%', padding: '12px 24px', borderRadius: 10, border: 'none',
          background: 'linear-gradient(135deg, #238636, #2ea043)',
          color: '#fff', fontSize: 15, fontWeight: 600, cursor: 'pointer',
          transition: 'opacity 0.15s ease',
        }}
          onMouseOver={e => e.currentTarget.style.opacity = '0.9'}
          onMouseOut={e => e.currentTarget.style.opacity = '1'}
        >
          Start Debate
        </button>
      </form>
    </div>
  )
}

const labelStyle = {
  display: 'block', fontSize: 13, fontWeight: 600, color: '#e1e4e8', marginBottom: 6,
}

const inputStyle = {
  width: '100%', padding: '10px 14px', borderRadius: 8,
  border: '1px solid #1b1f27', background: '#111518', color: '#e1e4e8',
  fontSize: 14, outline: 'none',
  transition: 'border-color 0.15s ease',
}
