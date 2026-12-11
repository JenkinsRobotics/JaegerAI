import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorMessage, useGateway } from '../../live/api'

interface Card {
  card_id: string
  title: string
}

export default function WorkBoard() {
  const board = useGateway<{ columns: Record<string, Card[]> }>('/v1/board')
  const [title, setTitle] = useState('')
  const create = useMutation({
    mutationFn: (name: string) => api('/v1/board/cards', { method: 'POST', body: { title: name } }),
    onSuccess: async () => { setTitle(''); await board.refetch() }
  })
  const move = useMutation({
    mutationFn: (move: { id: string; column: string }) =>
      api(`/v1/board/cards/${encodeURIComponent(move.id)}/move`, { method: 'POST', body: { column: move.column } }),
    onSuccess: () => board.refetch()
  })
  const columns = Object.entries(board.data?.columns ?? {})
  return <section className="live-card">
    <form className="live-controls" onSubmit={event => { event.preventDefault(); create.mutate(title.trim()) }}>
      <input aria-label="Card title" value={title} onChange={event => setTitle(event.target.value)} />
      <button disabled={create.isPending || !title.trim()}>Add card</button>
    </form>
    {(board.error || create.error || move.error) && <p role="alert">{errorMessage(board.error || create.error || move.error)}</p>}
    {columns.map(([column, cards]) => <section key={column}>
      <h2>{column.replaceAll('_', ' ')}</h2>
      {cards.map(card => <div className="live-list-row" key={card.card_id}>
        <strong>{card.title}</strong>
        <select aria-label={`Move ${card.title}`} value={column} disabled={move.isPending}
          onChange={event => move.mutate({ id: card.card_id, column: event.target.value })}>
          {columns.map(([key]) => <option key={key} value={key}>{key.replaceAll('_', ' ')}</option>)}
        </select>
      </div>)}
    </section>)}
  </section>
}
