import {useEffect, useState} from 'react';
import {api, json} from './api.js';

function IncidentList({incidents, selectedId, onSelect}) {
  return <aside className="sidebar">
    <div className="brand"><span className="brand-mark">T</span><div><strong>Traceback</strong><small>Evidence-first investigations</small></div></div>
    <p className="eyebrow">Active incidents</p>
    <div className="incident-list">
      {incidents.map(incident => <button key={incident.id}
        className={`incident-item ${selectedId === incident.id ? 'active' : ''}`}
        onClick={() => onSelect(incident.id)}>
        <span className="severity-dot" />
        <span><strong>{incident.title}</strong><small>{incident.failed_asset_name} · {incident.failed_test}</small></span>
      </button>)}
    </div>
    <div className="sidebar-note"><strong>Bounded by design</strong><p>Five metadata tools. Six calls maximum. Every conclusion needs evidence.</p></div>
  </aside>;
}

function StatusChecks({validation}) {
  const labels = {
    evidence_ids_valid: 'Evidence IDs exist',
    lineage_valid: 'Cause is upstream',
    timestamps_valid: 'Change preceded failure',
    blast_radius_valid: 'Impact follows lineage',
    owner_valid: 'Owner matches metadata'
  };
  return <div className="checks">{Object.entries(labels).map(([key, label]) =>
    <span key={key} className={validation[key] ? 'pass' : 'fail'}>{validation[key] ? '✓' : '×'} {label}</span>
  )}</div>;
}

function EmptyInvestigation({incident, loading, onInvestigate}) {
  return <section className="empty-state panel">
    <div className="radar"><span /><span /><i /></div>
    <p className="eyebrow">Awaiting investigation</p>
    <h2>Turn a failed test into an evidence-backed explanation.</h2>
    <p>Traceback will inspect upstream lineage, recent changes, test history and ownership for <strong>{incident.failed_asset_name}</strong>.</p>
    <button className="primary" disabled={loading} onClick={onInvestigate}>
      {loading ? 'Investigating evidence…' : 'Investigate root cause'}
    </button>
  </section>;
}

function EvidenceDrawer({item, onClose}) {
  if (!item) return null;
  return <div className="drawer-backdrop" onClick={onClose}>
    <aside className="drawer" onClick={event => event.stopPropagation()}>
      <button className="close" onClick={onClose} aria-label="Close evidence">×</button>
      <p className="eyebrow">Evidence · {item.kind.replaceAll('_', ' ')}</p>
      <h2>{item.id}</h2>
      <p className="evidence-title">{item.title}</p>
      <dl>
        <div><dt>Asset</dt><dd>{item.asset_name}</dd></div>
        <div><dt>Occurred</dt><dd>{new Date(item.occurred_at).toLocaleString()}</dd></div>
        {Object.entries(item.details).map(([key, value]) =>
          <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{String(value)}</dd></div>
        )}
      </dl>
      <p className="drawer-note">This record is stored metadata, not model-generated text.</p>
    </aside>
  </div>;
}

function InvestigationResult({result, onEvidence}) {
  const insufficient = result.status === 'insufficient_evidence';
  return <div className="result-grid">
    <section className={`root-card ${insufficient ? 'warning' : ''}`}>
      <div className="result-status"><span>{insufficient ? '!' : '✓'}</span>{insufficient ? 'Investigation incomplete' : 'Validated investigation'}</div>
      <p className="eyebrow">{insufficient ? 'Evidence boundary' : 'Most likely root cause'}</p>
      <h2>{insufficient ? 'Not enough evidence to name a cause' : result.root_cause.title}</h2>
      <p>{insufficient ? result.reasoning[0] : result.root_cause.description}</p>
      {!insufficient && <>
        <div className="strength"><span>Evidence strength</span><strong>{result.root_cause.evidence_strength}</strong><small>Score {result.root_cause.ranking_score} · lead {result.root_cause.score_margin}</small></div>
        <div className="score-features">{result.root_cause.score_features.map(feature => <span key={feature}>{feature.replaceAll('_', ' ')}</span>)}</div>
      </>}
      {insufficient && result.candidate_assessments?.length > 1 && <div className="candidate-ties">
        {result.candidate_assessments.slice(0, 2).map(candidate => <span key={candidate.evidence_id}>{candidate.evidence_id} <strong>{candidate.score}</strong></span>)}
      </div>}
    </section>

    <section className="panel lineage-panel">
      <div className="section-title"><div><p className="eyebrow">Lineage</p><h3>Cause-to-impact path</h3></div><span>{result.affected_assets.length} affected</span></div>
      <div className="lineage-path">{result.lineage_path.map((name, index) =>
        <div className="path-part" key={`${name}-${index}`}><span className={index === 0 ? 'source-node' : index === 1 ? 'failed-node' : ''}>{name}</span>{index < result.lineage_path.length - 1 && <i>→</i>}</div>
      )}</div>
      <div className="impact-list">{result.affected_assets.map(asset =>
        <div key={asset.asset_id}><strong>{asset.name}</strong><small>{asset.distance === 0 ? 'Failed directly' : `${asset.distance} level${asset.distance > 1 ? 's' : ''} downstream`}</small></div>
      )}</div>
    </section>

    <section className="panel owner-panel">
      <p className="eyebrow">Suggested owner</p>
      <h3>{result.owner?.team || 'Ownership metadata missing'}</h3>
      <p>{result.owner ? `Owns ${result.owner.asset}, where the selected cause occurred.` : 'Add an owner before routing this incident.'}</p>
    </section>

    <section className="panel evidence-panel">
      <div className="section-title"><div><p className="eyebrow">Evidence</p><h3>Inspect every factual source</h3></div><span>{result.evidence.length} records</span></div>
      <div className="evidence-list">{result.evidence.map(item =>
        <button key={item.id} onClick={() => onEvidence(item)}>
          <span className={`kind ${item.kind}`}>{item.kind.replaceAll('_', ' ')}</span>
          <strong>{item.title}</strong><small>{item.id} · {item.asset_name}</small>
        </button>
      )}</div>
    </section>

    <section className="panel trace-panel">
      <p className="eyebrow">Investigation trace</p>
      <h3>What the investigator inspected</h3>
      <ol>{result.tool_trace.map(step => <li key={step.step}>
        <span>{step.step}</span><div><strong>{step.tool}</strong><small>{step.result}</small></div>
      </li>)}</ol>
    </section>

    <section className="panel validation-panel">
      <div className="section-title"><div><p className="eyebrow">Trust boundary</p><h3>Deterministic validation</h3></div><span className="engine-pill">{result.engine}</span></div>
      <StatusChecks validation={result.validation} />
      <p className="validation-note">The model may rank candidates. Code owns graph traversal, timestamps, blast radius, ownership and evidence integrity.</p>
    </section>
  </div>;
}

function Benchmark({benchmark}) {
  if (!benchmark) return null;
  return <section className="benchmark panel">
    <div className="section-title"><div><p className="eyebrow">Measured, not claimed</p><h3>Seeded incident benchmark</h3></div><strong>{benchmark.correct}/{benchmark.total} correct</strong></div>
    <div className="benchmark-compare">{benchmark.approaches.map(approach =>
      <div key={approach.name}><span>{approach.name}</span><strong>{approach.correct}/{benchmark.total}</strong><small>{Math.round(approach.accuracy * 100)}% top-1 accuracy</small></div>
    )}</div>
    <div className="benchmark-bar"><span style={{width: `${benchmark.accuracy * 100}%`}} /></div>
    <div className="benchmark-rows">{benchmark.rows.map(row =>
      <div key={row.incident_id}><span className={row.correct ? 'correct' : 'incorrect'}>{row.correct ? '✓' : '×'}</span><strong>{row.title}</strong><small>{row.predicted || 'abstained'}</small></div>
    )}</div>
    <p>{benchmark.note}</p>
  </section>;
}

export default function App() {
  const [incidents, setIncidents] = useState([]);
  const [selectedId, setSelectedId] = useState('');
  const [incident, setIncident] = useState(null);
  const [result, setResult] = useState(null);
  const [benchmark, setBenchmark] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    Promise.all([api('/incidents'), api('/benchmark')]).then(([items, report]) => {
      setIncidents(items); setBenchmark(report);
      if (items.length) setSelectedId(items[0].id);
    }).catch(requestError => setError(requestError.message));
  }, []);

  useEffect(() => {
    if (!selectedId) return;
    setResult(null); setError('');
    api(`/incidents/${selectedId}`).then(setIncident)
      .catch(requestError => setError(requestError.message));
  }, [selectedId]);

  async function runInvestigation() {
    setLoading(true); setError('');
    try {
      setResult(await api(`/incidents/${selectedId}/investigate`, json({mode: 'auto'})));
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setLoading(false);
    }
  }

  return <div className="app-shell">
    <IncidentList incidents={incidents} selectedId={selectedId} onSelect={setSelectedId} />
    <main className="main">
      <header className="topbar"><div><p className="eyebrow">Data operations · active incident</p><h1>{incident?.title || 'Loading incidents…'}</h1></div><span className="live-pill"><i /> Metadata online</span></header>
      {incident && <section className="incident-summary">
        <div><span>Failed asset</span><strong>{incident.failed_asset_name}</strong></div>
        <div><span>Test</span><strong>{incident.failed_test || 'unknown'}</strong></div>
        <div><span>Column</span><strong>{incident.failed_column || 'asset-level'}</strong></div>
        <div><span>Detected</span><strong>{new Date(incident.detected_at).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}</strong></div>
        {result && <button className="secondary" onClick={runInvestigation} disabled={loading}>Run again</button>}
      </section>}
      {error && <p className="error" role="alert">{error}</p>}
      {incident && !result && <EmptyInvestigation incident={incident} loading={loading} onInvestigate={runInvestigation} />}
      {result && <InvestigationResult result={result} onEvidence={setEvidence} />}
      <Benchmark benchmark={benchmark} />
    </main>
    <EvidenceDrawer item={evidence} onClose={() => setEvidence(null)} />
  </div>;
}
