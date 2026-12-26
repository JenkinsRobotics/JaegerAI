import type {BotDmMessage, BotExchangeRecord} from '../gateway/types';

export const filters = ['All', 'Direct', 'Ares', 'Team'] as const;
const millis = (n:number) => n > 1e12 ? n : n * 1000;
export function timeline(id:string, name:string, messages:BotDmMessage[], exchanges:BotExchangeRecord[], filter:typeof filters[number]) {
  const label = (bot:string) => bot === id ? name : bot === 'ares' ? 'Ares' : '@' + bot;
  const rows = (filter === 'All' || filter === 'Direct' ? messages : []).map(m => ({
    key:'dm:'+m.id, at:millis(m.created_at), author:m.role === 'user' ? 'You' : name,
    body:m.content, tag:'Direct', role:m.role,
  }));
  for (const ex of exchanges) {
    const {source_bot_id:from, target_bot_id:to, exchange_id:key} = ex;
    if (from !== id && to !== id) continue;
    const peer = from === id ? to : from;
    if (filter !== 'All' && filter !== (peer === 'ares' ? 'Ares' : 'Team')) continue;
    rows.push({key:key+':request', at:millis(ex.created_at), author:`${label(from)} → ${label(to)}`,
      body:ex.text, tag:`Handoff · ${ex.status}`, role:'handoff'});
    if (ex.reply_text) rows.push({key:key+':reply', at:millis(ex.updated_at || ex.created_at),
      author:`${label(to)} → ${label(from)}`, body:ex.reply_text, role:'reply',
      tag:ex.reply_text.length >= 4000 ? 'Reply · may be truncated' : 'Reply'});
  }
  return rows.sort((a,b) => a.at-b.at);
}
