import type {AutonomyBoardState,Goal} from '../Work.tsx';
export function summarize(goals?:Goal[], items?:AutonomyBoardState['items']) {
  const active=goals?.filter(g=>g.status==='active');
  const runnable=items?.filter(t=>['ready','working'].includes(t.state));
  return {
    active,runnable,
    gaps:runnable && active?.filter(g=>!runnable.some(t=>t.goal_id===g.goal_id)),
    blocked:items?.filter(t=>['waiting','failed','needs_person','for_review'].includes(t.state)),
    done:items?.filter(t=>t.state==='done').sort((a,b)=>(b.updated_at??0)-(a.updated_at??0)).slice(0,5)
  };
}
