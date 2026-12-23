import type {AgentConfigurationDraft} from './agent-management';
import {BackendRequestError,type BackendSession,type AgentTestIdentity,type RunFrame} from './backend-client';
import {buildApprovalResponses,createApprovalDraft,createApprovalIdentity,parseApproval,updateApprovalChoice,type ApprovalChoice,type ApprovalDraft} from './approval-decisions';
import {RunProjection,terminalRun} from './run-projection';
import {RunStream} from './run-stream';
import {compactCommandNotice, type CompactionView} from './manual-compaction';
import {observationFailure} from './observation-recovery';

export type AgentTestClient=Pick<BackendSession,'createAgentTest'|'sendAgentTest'|'submitAgentTestApproval'|'cancelAgentTest'|'closeAgentTest'|'closeRemainingAgentTests'>;

function isKnownRejection(failure:unknown) {
  if(!(failure instanceof BackendRequestError))return false;
  if(failure.status<500)return failure.status!==409;
  if(failure.status!==503)return false;
  try {return JSON.parse(failure.detail)?.detail?.code==='approval_configuration_unavailable';}
  catch {return false;}
}

/** 单个编辑器的临时测试所有者；不访问前端持久存储或正式会话列表。 */
export class AgentTestController {
  private projection=new RunProjection();
  private listeners=new Set<()=>void>();
  private test:AgentTestIdentity|null=null;
  private creationTask:Promise<AgentTestIdentity>|null=null;
  private isCreationResultUnknown=false;
  private streamController:AbortController|null=null;
  private closeTask:Promise<void>|null=null;
  private inputVersion=0;
  private snapshot={...this.projection.snapshot(),input:'',sending:false,closing:false,cancelling:false,
    notice:null as string|null,sendFailure:null as CompactionView['sendFailure'],
    isCloseFailed:false,isApproving:false,isResultUnknown:false,approvalDraft:null as ApprovalDraft|null,acceptedApprovalIdentity:null as string|null,
    error:null as string|null,lastDraft:null as string|null,acceptedSendId:null as string|null};
  constructor(private session:Partial<AgentTestClient>){}
  subscribe=(listener:()=>void)=>{this.listeners.add(listener);return()=>{this.listeners.delete(listener);};};
  getSnapshot=()=>this.snapshot;
  getCompactionView=():CompactionView=>{
    const isStreaming=Boolean(this.streamController)&&!this.snapshot.sending;
    const hasFailed=Boolean(this.snapshot.sendFailure);
    return {...this.snapshot,verified:!hasFailed&&!isStreaming,
      observation:hasFailed?'failed':isStreaming?'open':'closed'};
  };
  private publish(update:Partial<typeof this.snapshot>={}) {
    const projection=this.projection.snapshot();
    const run=projection.run;
    const approval=run?.status==='interrupted' ? this.projection.approval(projection.events[run.run_id]??[],true) : null;
    const draft=update.approvalDraft??this.snapshot.approvalDraft;
    const approvalDraft=run&&approval ? (
      draft?.identity===createApprovalIdentity(run.run_id,approval.request.payload) ? draft : createApprovalDraft(run.run_id,approval.request.payload)
    ) : null;
    this.snapshot={...this.snapshot,...projection,...update,approvalDraft};
    this.listeners.forEach(listener=>listener());
  }
  canEditInput=()=>!this.snapshot.closing&&!this.snapshot.isCloseFailed;
  updateInput=(input:string)=>{if(this.canEditInput()){this.inputVersion++;this.publish({input});}};
  canSend=()=>!this.streamController&&this.canEditInput()&&!this.snapshot.cancelling&&!this.snapshot.isResultUnknown
    &&(!this.snapshot.run||terminalRun(this.snapshot.run));
  canCancel=()=>Boolean(this.session.cancelAgentTest&&this.snapshot.run&&!terminalRun(this.snapshot.run)
    &&this.canEditInput()&&!this.snapshot.cancelling&&!this.snapshot.isApproving);
  canEditApproval=(identity:string)=>{
    const draft=this.snapshot.approvalDraft;
    return Boolean(this.session.submitAgentTestApproval&&draft?.identity===identity&&!this.streamController
      &&this.canEditInput()&&!this.snapshot.cancelling&&!this.snapshot.isResultUnknown&&!parseApproval(draft.request).issue);
  };
  canSubmitApproval=(identity:string)=>this.canEditApproval(identity)&&Boolean(buildApprovalResponses(this.snapshot.approvalDraft!));
  chooseApproval=(identity:string,interruptId:string,index:number,choice:Partial<ApprovalChoice>)=>{
    if(this.canEditApproval(identity))this.publish({approvalDraft:updateApprovalChoice(this.snapshot.approvalDraft!,interruptId,index,choice)});
  };

  private receiveFrame(stream:RunStream,frame:RunFrame,onAccepted:()=>Partial<typeof this.snapshot>) {
    if(frame.event==='metadata'&&frame.data.usage&&frame.data.usage_pending===undefined){
      frame={...frame,data:{...frame.data,usage_pending:false}};
    }
    const isFirstMetadata=stream.receive(frame);
    const run=this.projection.run;
    if(run&&frame.event==='event'&&frame.data.category==='lifecycle'&&frame.data.payload.status==='error'){
      const {message,error_code}=frame.data.payload;
      this.projection.metadata({...run,error:message,error_code});
    }
    const update=isFirstMetadata?onAccepted():{};
    if(run&&terminalRun(run)&&this.snapshot.isResultUnknown){
      update.isResultUnknown=false;
      update.error=null;
    }
    this.publish(update);
  }
  private requireRunResult(stream:RunStream) {
    if(!stream.finish()||(this.snapshot.run?.status==='interrupted'&&!this.snapshot.approvalDraft)){
      throw new Error('测试未收到完整运行结果');
    }
  }
  private reportStreamFailure(stream:RunStream,failure:unknown,label:string,isRequestSent:boolean) {
    const run=this.projection.run;
    const hasRunResult=run&&run.run_id===stream.runId&&(terminalRun(run)
      || run.status==='interrupted'&&this.snapshot.approvalDraft?.runId===run.run_id);
    if(hasRunResult&&failure instanceof TypeError)return;
    const isResultUnknown=(isRequestSent||this.isCreationResultUnknown)&&!hasRunResult&&!isKnownRejection(failure);
    this.publish({isResultUnknown,error:`${label}${isResultUnknown?'结果未确认':'失败'}：${String(failure)}`,
      ...(stream.runId&&stream.runId===run?.run_id?{sendFailure:observationFailure(failure)}:{})});
  }
  private endStream(controller:AbortController) {
    if(this.streamController!==controller)return;
    this.streamController=null;
    const run=this.projection.run;
    this.publish({sending:false,isApproving:false,cancelling:this.snapshot.cancelling&&!(run&&terminalRun(run))});
  }

  send=async(draft:AgentConfigurationDraft,command?:'/compact')=>{
    const message=command??this.snapshot.input;
    if(!this.canSend()||!message.trim())return;
    const notice=compactCommandNotice(this.test?this.getCompactionView():null,message);
    if(notice){this.publish({notice});return;}
    const sendRequest={message,draft:structuredClone(draft)};
    const submittedVersion=this.inputVersion;
    const controller=this.streamController=new AbortController();
    const stream=new RunStream(this.projection);
    let isRequestSent=false;
    this.publish({sending:true,error:null,notice:null});
    try {
      if(!this.session.createAgentTest||!this.session.sendAgentTest)throw new Error('当前连接不支持草稿测试');
      if(!this.test){
        this.creationTask=this.session.createAgentTest();
        try {this.test=await this.creationTask;}
        catch(failure){this.isCreationResultUnknown=!isKnownRejection(failure);throw failure;}
        finally {this.creationTask=null;}
      }
      if(controller.signal.aborted||this.snapshot.closing)return;
      const test=this.test;
      isRequestSent=true;
      await this.session.sendAgentTest(test.test_session_id,test.thread_id,sendRequest,frame=>{
        if(controller.signal.aborted)return;
        this.receiveFrame(stream,frame,()=>({
          sending:false,sendFailure:null,lastDraft:JSON.stringify(sendRequest.draft),acceptedSendId:stream.runId,acceptedApprovalIdentity:null,
          ...(command===undefined&&this.inputVersion===submittedVersion?{input:''}:{}),
        }));
      },controller.signal);
      if(!controller.signal.aborted)this.requireRunResult(stream);
    } catch(failure) {
      if(!controller.signal.aborted)this.reportStreamFailure(stream,failure,'测试发送',isRequestSent);
    } finally {
      this.endStream(controller);
    }
  };
  submitApproval=async(identity:string)=>{
    if(!this.canSubmitApproval(identity)||!this.test||!this.session.submitAgentTestApproval)return;
    const test=this.test;
    const draft=this.snapshot.approvalDraft!;
    const submission={checkpoint_id:draft.request.checkpoint.configurable.checkpoint_id,responses:buildApprovalResponses(draft)!};
    const controller=this.streamController=new AbortController();
    const stream=new RunStream(this.projection,draft.runId);
    this.publish({isApproving:true,error:null});
    try {
      await this.session.submitAgentTestApproval(test.test_session_id,test.thread_id,draft.runId,submission,frame=>{
        if(controller.signal.aborted)return;
        this.receiveFrame(stream,frame,()=>({isApproving:false,acceptedApprovalIdentity:identity}));
      },controller.signal);
      if(!controller.signal.aborted)this.requireRunResult(stream);
    } catch(failure) {
      if(!controller.signal.aborted)this.reportStreamFailure(stream,failure,'审批提交',true);
    } finally {
      this.endStream(controller);
    }
  };
  cancel=async()=>{
    const test=this.test,run=this.snapshot.run;
    if(!test||!run||!this.canCancel())return;
    const isCurrentCancellation=()=>this.test===test&&this.snapshot.run?.run_id===run.run_id&&this.snapshot.cancelling;
    this.publish({cancelling:true,error:null});
    try {
      const snapshot=await this.session.cancelAgentTest!(test.test_session_id,test.thread_id,run.run_id);
      if(!isCurrentCancellation())return;
      if(!terminalRun(snapshot))throw new Error('取消尚未终结');
      this.projection.metadata(snapshot);
      this.publish({cancelling:false,isResultUnknown:false,error:null});
    } catch(failure){
      if(!isCurrentCancellation())return;
      const isCancellationUnknown=!isKnownRejection(failure);
      this.publish({cancelling:false,isResultUnknown:this.snapshot.isResultUnknown||isCancellationUnknown,
        error:`${isCancellationUnknown?'停止结果未确认':'取消测试失败'}：${String(failure)}`});
    }
  };
  close=():Promise<void>=>{
    if(this.closeTask)return this.closeTask;
    this.publish({closing:true,error:null});
    this.closeTask=(async()=>{
      // 已发出的创建可能还未返回 ID。等这次请求完成后关闭它。
      const test=this.test??await this.creationTask?.catch(()=>null);
      if(test)await this.session.closeAgentTest!(test.test_session_id);
      else if(this.isCreationResultUnknown){
        if(!this.session.closeRemainingAgentTests)throw new Error('当前连接无法清理遗留测试');
        await this.session.closeRemainingAgentTests();
      }
      this.streamController?.abort();
      this.streamController=null;
      this.test=null;
      this.isCreationResultUnknown=false;
      this.projection=new RunProjection();
      this.publish({input:'',sending:false,closing:false,isCloseFailed:false,cancelling:false,isApproving:false,isResultUnknown:false,
        acceptedApprovalIdentity:null,lastDraft:null,acceptedSendId:null,error:null,notice:null,sendFailure:null});
    })().catch(failure=>{this.publish({closing:false,isCloseFailed:true,error:`结束测试失败：${String(failure)}`});throw failure;}).finally(()=>{this.closeTask=null;});
    return this.closeTask;
  };
  dispose=()=>{void this.close().catch(()=>{});};
}
