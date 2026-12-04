import {useEffect,useRef,useState} from 'react';
import {BackendRequestError,type BackendSession} from '../../backend-client';
import type {AgentCatalog} from '../../agent-management';

export function useAgentActions(session:Pick<BackendSession,'listAgents'>|null,onCatalog:(catalog:AgentCatalog)=>void|Promise<void>) {
  const [isPending,setIsPending]=useState(false);
  const [isResultUnknown,setIsResultUnknown]=useState(false);
  const [needsRefresh,setNeedsRefresh]=useState(false);
  const [error,setError]=useState<string|null>(null);
  const [notice,setNotice]=useState<string|null>(null);
  const isPendingRef=useRef(false),generation=useRef(0);
  const requiresRefresh=isResultUnknown||needsRefresh;
  useEffect(()=>{generation.current++;isPendingRef.current=false;setIsPending(false);setIsResultUnknown(false);setNeedsRefresh(false);setError(null);setNotice(null);return()=>{generation.current++;};},[session]);
  async function performAction(performChange:()=>Promise<void>,successNotice:string) {
    if(!session||isPendingRef.current||requiresRefresh)return;
    const requestGeneration=generation.current;
    let hasCommitted=false;
    isPendingRef.current=true;setIsPending(true);setError(null);setNotice(null);
    try {
      await performChange();
      hasCommitted=true;
      if(requestGeneration!==generation.current)return;
      const catalog=await session.listAgents();
      if(requestGeneration!==generation.current)return;
      await onCatalog(catalog);
      if(requestGeneration===generation.current)setNotice(successNotice);
    } catch(failure) {
      if(requestGeneration!==generation.current)return;
      if(hasCommitted){
        setNeedsRefresh(true);
        setNotice(successNotice);
        setError(`刷新智能体状态失败：${failure instanceof Error?failure.message:String(failure)}`);
        return;
      }
      const isRejected=failure instanceof BackendRequestError&&[400,404,409,422].includes(failure.status);
      setIsResultUnknown(!isRejected);
      setError(`${isRejected?'操作失败':'操作结果待核实'}：${failure instanceof Error?failure.message:String(failure)}`);
    } finally {if(requestGeneration===generation.current){isPendingRef.current=false;setIsPending(false);}}
  }
  async function verifyResult() {
    if(!session||isPendingRef.current)return;
    const requestGeneration=generation.current;
    isPendingRef.current=true;setIsPending(true);
    try {
      const catalog=await session.listAgents();
      if(requestGeneration!==generation.current)return;
      await onCatalog(catalog);
      if(requestGeneration!==generation.current)return;
      setIsResultUnknown(false);setNeedsRefresh(false);setError(null);setNotice('已读取最新保存状态，请核对后再操作。');
    } catch(failure) {if(requestGeneration===generation.current)setError(`核实失败：${String(failure)}`);}
    finally {if(requestGeneration===generation.current){isPendingRef.current=false;setIsPending(false);}}
  }
  return {isPending,isResultUnknown,requiresRefresh,error,notice,performAction,verifyResult};
}
