import {House,Clapperboard,Bot,CodeXml,MoreHorizontal,BookOpen,Building2,Briefcase,Laptop,ScrollText} from 'lucide-react';
import {FooterIcon} from '../status/FooterIcon.tsx';
import type {DestinationIconId} from './destinations.ts';
export function NavIcon({ id }: { id: DestinationIconId }) {
  switch (id) {
    case 'home': return <House size={18} />;
    case 'creative': return <Clapperboard size={18} />;
    case 'robotics': return <Bot size={18} />;
    case 'developer': return <CodeXml size={18} />;
    case 'more': return <MoreHorizontal size={18} />;
    case 'message': return <FooterIcon name="message" size={18} />;
    case 'robot': return <FooterIcon name="robot" size={18} />;
    case 'circle-square': return <FooterIcon name="circle-square" size={18} />;
    case 'plug': return <FooterIcon name="plug" size={18} />;
    case 'file': return <FooterIcon name="file" size={18} />;
    case 'clock': return <FooterIcon name="clock" size={18} />;
    case 'inbox': return <FooterIcon name="inbox" size={18} />;
    case 'book-open': return <BookOpen size={18} strokeWidth={1.75} aria-hidden="true" />;
    case 'building': return <Building2 size={18} strokeWidth={1.75} aria-hidden="true" />;
    case 'briefcase': return <Briefcase size={18} strokeWidth={1.75} aria-hidden="true" />;
    case 'laptop': return <Laptop size={18} strokeWidth={1.75} aria-hidden="true" />;
    case 'scroll-text': return <ScrollText size={18} strokeWidth={1.75} aria-hidden="true" />;
    case 'settings': return <FooterIcon name="settings-cog" size={18} />;
  }
}
