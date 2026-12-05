import { useEffect, useRef, useState } from 'react'
import { apiClient } from '../services/apiClient'
import './SyncStatusModal.css'

const phases = {
  idle: ['À jour', 'Le programme surveille les prochaines modifications.', 'ok'],
  sending: ['Synchronisation en cours', 'Lecture et envoi des modifications locales…', 'busy'],
  error: ['En attente de reprise', 'Le programme réessaiera automatiquement.', 'warning'],
  stopped: ['Programme arrêté ou inactif', 'Lancez synchroniser.py sur le poste local pour reprendre.', 'neutral'],
  received: ['Données reçues', 'Le site a confirmé la réception du dernier lot.', 'ok'],
  waiting: ['En attente du premier envoi', 'Aucun lot reçu pour le moment.', 'neutral'],
}

function date(value) {
  return value ? new Date(value).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' }) : 'Aucun envoi confirmé'
}

export default function SyncStatusModal({ onClose }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const panel = useRef(null)

  useEffect(() => {
    const previous = document.activeElement
    panel.current?.querySelector('button')?.focus()
    function keyboard(event) {
      if (event.key === 'Escape') onClose()
      if (event.key === 'Tab') {
        const buttons = panel.current?.querySelectorAll('button:not(:disabled)')
        if (!buttons?.length) return
        const first = buttons[0]
        const last = buttons[buttons.length - 1]
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
      }
    }
    document.addEventListener('keydown', keyboard)
    return () => { document.removeEventListener('keydown', keyboard); previous?.focus() }
  }, [onClose])

  useEffect(() => {
    let active = true
    let timer
    async function load() {
      try {
        const next = await apiClient.get('/misenjour/statut/')
        if (active) { setData(next); setError('') }
      } catch (failure) {
        if (active) setError(failure.message || 'Le suivi est momentanément indisponible.')
      } finally {
        if (active) { setLoading(false); timer = setTimeout(load, 5000) }
      }
    }
    load()
    return () => { active = false; clearTimeout(timer) }
  }, [refresh])

  const [label, description, tone] = phases[data?.phase] || ['Chargement du suivi', 'Connexion au suivi…', 'neutral']
  return (
    <div className="modal-backdrop sync-backdrop" onClick={(event) => { if (event.target === event.currentTarget) onClose() }}>
      <section className="sync-panel" role="dialog" aria-modal="true" aria-labelledby="sync-title" ref={panel}>
        <header className="modal-header">
          <div><p>Administration</p><h2 id="sync-title">Suivi de synchronisation</h2></div>
          <button className="icon-action" type="button" onClick={onClose} aria-label="Fermer le suivi">×</button>
        </header>
        {error && <div className="sync-error" role="alert">{error} {data && 'Les informations ci-dessous peuvent être anciennes.'}</div>}
        <div className={`sync-state sync-${error ? 'warning' : tone}`} role="status">
          <span className="sync-dot" aria-hidden="true" />
          <div><strong>{error && !data ? 'Suivi indisponible' : label}</strong><p>{error && !data ? 'Utilisez Actualiser pour réessayer.' : description}</p></div>
        </div>
        {data && <>
          <div className="sync-metrics">
            <div><strong>{data.pending_changes + data.pending_deletes}</strong><span>En attente d’envoi</span></div>
            <div><strong>{data.revision}</strong><span>Lots confirmés</span></div>
          </div>
          <dl className="sync-details">
            <div><dt>{data.mode === 'receiver' ? 'Dernière réception' : 'Dernier envoi confirmé'}</dt><dd>{date(data.last_success)}</dd></div>
            {data.mode === 'sender' && <div><dt>Dernier lot envoyé</dt><dd>{data.sent_changes} modification(s) · {data.sent_deletes} suppression(s)</dd></div>}
            <div><dt>Destination</dt><dd>sublimeboma.pythonanywhere.com</dd></div>
          </dl>
          {data.last_error && <p className="sync-error">{data.last_error}</p>}
          {data.mode === 'sender' && <p className="sync-note">Les changements sont vérifiés toutes les 30 secondes lorsque le programme est lancé. Le compteur affiche les lots préparés en attente.</p>}
        </>}
        <footer className="sync-footer"><small>Suivi actualisé toutes les 5 secondes</small>
          <button type="button" className="ghost-action" disabled={loading} onClick={() => { setLoading(true); setRefresh((value) => value + 1) }}>{loading ? 'Chargement…' : 'Actualiser'}</button>
        </footer>
      </section>
    </div>
  )
}
