import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { gatewayApi } from '@/lib/workbench-backend'

const api = gatewayApi(window.fetch.bind(window))

interface Card {
  card_id: string
  title: string
}

export default function WorkBoard() {
  const board = useQuery({
    queryKey: ['/v1/board'],
    queryFn: () => api<{ columns: Record<string, Card[]> }>('/v1/board')
  })
  const [title, setTitle] = useState('')
  const create = useMutation({
    mutationFn: (name: string) => api('/v1/board/cards', 'POST', { title: name }),
    onSuccess: async () => { setTitle(''); await board.refetch() }
  })
  const move = useMutation({
    mutationFn: (move: { id: string; column: string }) =>
      api(`/v1/board/cards/${encodeURIComponent(move.id)}/move`, 'POST', { column: move.column }),
    onSuccess: () => board.refetch()
  })
  const columns = Object.entries(board.data?.columns ?? {})
  const error = board.error || create.error || move.error
  return <section className="mx-auto flex max-w-4xl flex-col gap-4 p-6">
    <form className="flex flex-wrap gap-3" onSubmit={event => { event.preventDefault(); create.mutate(title.trim()) }}>
      <input aria-label="Card title" value={title} onChange={event => setTitle(event.target.value)} />
      <button disabled={create.isPending || !title.trim()}>Add card</button>
    </form>
    {error && <p role="alert">{error.message}</p>}
    {columns.map(([column, cards]) => <section key={column}>
      <h2>{column.replaceAll('_', ' ')}</h2>
      {cards.map(card => <div className="flex items-center justify-between gap-3 p-2" key={card.card_id}>
        <strong>{card.title}</strong>
        <select aria-label={`Move ${card.title}`} value={column} disabled={move.isPending}
          onChange={event => move.mutate({ id: card.card_id, column: event.target.value })}>
          {columns.map(([key]) => <option key={key} value={key}>{key.replaceAll('_', ' ')}</option>)}
        </select>
      </div>)}
    </section>)}
  </section>
}
