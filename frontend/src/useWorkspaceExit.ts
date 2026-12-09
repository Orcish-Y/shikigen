import {useEffect,useState,type RefObject} from 'react';
import {invoke,isTauri} from '@tauri-apps/api/core';
import {listen} from '@tauri-apps/api/event';
import type {AgentEditorHandle} from './components/agents/AgentEditor';

export interface WorkspaceExitGuard {
  status:'connecting'|'ready'|'failed';
  reconnect:()=>void;
}

export function useWorkspaceExit(editor:RefObject<AgentEditorHandle|null>):WorkspaceExitGuard {
  const [status,setStatus]=useState<WorkspaceExitGuard['status']>(()=>isTauri()?'connecting':'ready');
  const [attempt,setAttempt]=useState(0);
  useEffect(()=>{
    if(!isTauri())return;
    let isDisposed=false;
    let exitRequest:{id:number;canRetry:boolean}|null=null;
    let unsubscribe:(()=>void)|undefined;

    function receive(requestId:number|null) {
      if(isDisposed||requestId===null)return;
      if(exitRequest&&(requestId<exitRequest.id||requestId===exitRequest.id&&!exitRequest.canRetry))return;
      const request={id:requestId,canRetry:false};
      exitRequest=request;
      function resolve(shouldExit:boolean) {
        if(isDisposed||exitRequest!==request)return;
        void invoke('resolve_workspace_exit',{requestId:request.id,shouldExit}).catch(error=>{
          request.canRetry=true;
          console.error('无法确认退出应用',error);
        });
      }
      if(editor.current)editor.current.requestLeave(()=>resolve(true),()=>resolve(false));
      else resolve(true);
    }

    void (async()=>{
      unsubscribe=await listen<number>('workspace-exit-requested',event=>receive(event.payload));
      if(isDisposed){unsubscribe();return;}
      receive(await invoke<number|null>('register_workspace_exit_listener'));
      if(!isDisposed)setStatus('ready');
    })().catch(error=>{
      if(isDisposed)return;
      setStatus('failed');
      console.error('无法订阅退出请求',error);
    });
    return()=>{isDisposed=true;unsubscribe?.();};
  },[editor,attempt]);
  return {status,reconnect:()=>{setStatus('connecting');setAttempt(previous=>previous+1);}};
}
