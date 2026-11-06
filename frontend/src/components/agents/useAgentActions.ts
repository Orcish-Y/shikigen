import {useEffect,useRef,useState} from 'react';
import {BackendRequestError,type BackendSession} from '../../backend-client';
import type {AgentCatalog} from '../../agent-management';

export function useAgentActions(session:Pick<BackendSession,'listAgents'>|null,onCatalog:(catalog:AgentCatalog,isVerification:boolean)=>void|Promise<void>) {
  const [isPending,setIsPending]=useState(false);
  const [isResultUnknown,setIsResultUnknown]=useState(false);
  const [error,setError]=useState<string|null>(null);
  const [notice,setNotice]=useState<string|null>(null);
  const isPendingRef=useRef(false),generation=useRef(0);
  useEffect(()=>{generation.current++;isPendingRef.current=false;setIsPending(false);setIsResultUnknown(false);setError(null);setNotice(null);return()=>{generation.current++;};},[session]);
  async function performAction(performChange:()=>Promise<AgentCatalog>,successNotice:string) {
    if(!session||isPendingRef.current||isResultUnknown)return;
    const requestGeneration=generation.current;
    isPendingRef.current=true;setIsPending(true);setError(null);setNotice(null);
    try {
      const catalog=await performChange();
      if(requestGeneration!==generation.current)return;
      await onCatalog(catalog,false);
      if(requestGeneration===generation.current)setNotice(successNotice);
    } catch(failure) {
      if(requestGeneration!==generation.current)return;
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
      await onCatalog(catalog,true);
      if(requestGeneration!==generation.current)return;
      setIsResultUnknown(false);setError(null);setNotice('已读取最新保存状态，请核对后再操作。');
    } catch(failure) {if(requestGeneration===generation.current)setError(`核实失败：${String(failure)}`);}
    finally {if(requestGeneration===generation.current){isPendingRef.current=false;setIsPending(false);}}
  }
  return {isPending,isResultUnknown,error,notice,performAction,verifyResult};
}
