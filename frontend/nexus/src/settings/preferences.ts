import {useEffect} from 'react';
import type {Gateway} from '../gateway/types';
export function useSettingsAppearance(gateway:Gateway, apply:()=>void){
  useEffect(()=>{
    const root=document.documentElement;
    let generation=0;
    function refresh(){
      const id=++generation;
      const appearanceRead=gateway.settings?.read('appearance');
      if(!appearanceRead){root.dataset.nexusAppearanceReady='1';apply();return;}
      appearanceRead.then(d=>{
        if(id!==generation)return;
        if(d.theme==='light'||d.theme==='dark'||d.theme==='system') {
          root.dataset.nexusTheme=d.theme;
          apply();
        }
        if(typeof d.font_size==='number'&&d.font_size>=12&&d.font_size<=20)root.style.setProperty('--ns-size',`${d.font_size}px`);
        root.toggleAttribute('data-nexus-reduce',d.reduced_motion===true);
      }).catch(()=>{}).finally(()=>{if(id!==generation)return;root.dataset.nexusAppearanceReady='1';apply();});
    }
    refresh();window.addEventListener('nexus-settings-updated',refresh);
    return()=>{generation++;window.removeEventListener('nexus-settings-updated',refresh)};
  },[gateway,apply]);
}
