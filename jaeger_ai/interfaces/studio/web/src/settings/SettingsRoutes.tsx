import {Permissions} from './Permissions';
import {Embodiment} from './Embodiment';
import {SchemaSettings} from './SchemaSettings';
import {SettingsHome} from './SettingsHome';
import {Maintenance} from './Maintenance';
import {Credentials} from './Credentials';
import {DataSettings} from './DataSettings';
import {Shortcuts} from './Shortcuts';
import {SCHEMA_PAGES} from './catalog';
import {Capabilities} from './Capabilities';
import {About} from './About';
export function settingsRoute(page:string){
 if(page in SCHEMA_PAGES)return <SchemaSettings key={page} page={page}/>;
 if(page==='settings-home')return <SettingsHome/>;
 if(page==='updates'||page==='diagnostics')return <Maintenance key={page} page={page}/>;
 if(page==='credentials')return <Credentials/>;
 if(page==='data-settings')return <DataSettings/>;
 if(page==='shortcuts')return <Shortcuts/>;
 if(page==='permissions')return <Permissions/>;
 if(page==='embodiment')return <Embodiment/>;
 if(page==='about')return <About/>;
 if(page==='capabilities')return <Capabilities/>;
 return null;
}
