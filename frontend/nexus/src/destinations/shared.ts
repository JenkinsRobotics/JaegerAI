import type {ReactNode} from 'react';
import type {Gateway} from '../gateway/types';
export type PageProps={gateway:Gateway;go:(page:string,sid?:string)=>void;back:()=>void};
export type PopupProps=PageProps & {anchor:HTMLElement;account:string;refresh:()=>void};
export type MarketProps=PageProps & {items:{id:string;label:string;icon:ReactNode}[];pinned:string[];busy:boolean;note:string;toggle:(id:string)=>void};
