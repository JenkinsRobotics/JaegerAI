import { useContext } from 'react';
import { BesideChat } from './BrowserPane.tsx';
import { Markdown, MarkdownImages } from './chat/Markdown.tsx';

// Legacy chat allows HTTP links but does not load remote images.
export function ReplyMarkdown({ text, streaming }: { text: string; streaming: boolean }) {
  const open = useContext(BesideChat);
  return <MarkdownImages.Provider value={false}>
    <Markdown text={text} streaming={streaming} className="reply-markdown nx-chat-markdown" onOpenBeside={open} allowHttp />
  </MarkdownImages.Provider>;
}
