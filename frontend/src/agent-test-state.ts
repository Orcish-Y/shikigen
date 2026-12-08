import type {AgentConfigurationDraft} from './agent-management';
import type {BackendSession,AgentTestIdentity} from './backend-client';
import {RunProjection,terminalRun} from './run-projection';
import {RunStream} from './run-stream';

export type AgentTestClient=Pick<BackendSession,'createAgentTest'|'sendAgentTest'|'cancelAgentTest'|'closeAgentTest'>;

/** 单个编辑器的临时测试所有者；不访问前端持久存储或正式会话列表。 */
export class AgentTestController {
  private projection=new RunProjection();
  private listeners=new Set<()=>void>();
  private test:AgentTestIdentity|null=null;
  private creationTask:Promise<AgentTestIdentity>|null=null;
  private sendController:AbortController|null=null;
  private closeTask:Promise<void>|null=null;
  private inputVersion=0;
  private snapshot={...this.projection.snapshot(),input:'',sending:false,closing:false,cancelling:false,error:null as string|null,lastDraft:null as string|null,acceptedSendId:null as string|null};
  constructor(private session:Partial<AgentTestClient>){}
  subscribe=(listener:()=>void)=>{this.listeners.add(listener);return()=>{this.listeners.delete(listener);};};
  getSnapshot=()=>this.snapshot;
  private publish(update:Partial<typeof this.snapshot>={}) {
    this.snapshot={...this.snapshot,...this.projection.snapshot(),...update};
    this.listeners.forEach(listener=>listener());
  }
  updateInput=(input:string)=>{this.inputVersion++;this.publish({input});};
  canSend=()=>!this.sendController&&!this.snapshot.closing&&!this.snapshot.cancelling&&(!this.snapshot.run||terminalRun(this.snapshot.run));
  send=async(draft:AgentConfigurationDraft)=>{
    if(!this.canSend()||!this.snapshot.input.trim())return;
    const sendRequest={message:this.snapshot.input,draft:structuredClone(draft)};
    const submittedVersion=this.inputVersion;
    const controller=this.sendController=new AbortController();
    const stream=new RunStream(this.projection);
    this.publish({sending:true,error:null});
    try {
      if(!this.session.createAgentTest||!this.session.sendAgentTest)throw new Error('当前连接不支持草稿测试');
      if(!this.test){
        this.creationTask=this.session.createAgentTest();
        try {this.test=await this.creationTask;}
        finally {this.creationTask=null;}
      }
      if(controller.signal.aborted||this.snapshot.closing)return;
      const test=this.test;
      await this.session.sendAgentTest(test.test_session_id,test.thread_id,sendRequest,frame=>{
        if(controller.signal.aborted)return;
        // 草稿测试每轮只执行一次，带用量的后续帧来自这次执行的结算。
        if(frame.event==='metadata'&&frame.data.usage&&frame.data.usage_pending===undefined){
          frame={...frame,data:{...frame.data,usage_pending:false}};
        }
        const isFirstMetadata=stream.receive(frame);
        const run=this.projection.run;
        if(run&&frame.event==='event'&&frame.data.category==='lifecycle'&&frame.data.payload.status==='error'){
          const {message,error_code}=frame.data.payload;
          this.projection.metadata({...run,error:message,error_code});
        }
        this.publish(isFirstMetadata?{
          sending:false,lastDraft:JSON.stringify(sendRequest.draft),acceptedSendId:stream.runId,
          ...(this.inputVersion===submittedVersion?{input:''}:{}),
        }:{});
      },controller.signal);
      if(!controller.signal.aborted&&!stream.finish())throw new Error('测试未收到运行结果');
    } catch(failure) {
      if(!controller.signal.aborted)this.publish({error:`测试发送失败：${String(failure)}`});
    } finally {
      if(this.sendController===controller){
        this.sendController=null;
        const run=this.projection.run;
        this.publish({sending:false,cancelling:this.snapshot.cancelling&&!(run&&terminalRun(run))});
      }
    }
  };
  cancel=async()=>{
    const test=this.test,run=this.snapshot.run;
    if(!test||!run||terminalRun(run)||this.snapshot.cancelling||this.snapshot.closing)return;
    const isCurrentCancellation=()=>this.test===test&&this.snapshot.run?.run_id===run.run_id&&this.snapshot.cancelling;
    this.publish({cancelling:true,error:null});
    try {
      const snapshot=await this.session.cancelAgentTest!(test.test_session_id,test.thread_id,run.run_id);
      if(!isCurrentCancellation())return;
      if(!terminalRun(snapshot))throw new Error('取消尚未终结');
      this.projection.metadata(snapshot);
      this.publish({cancelling:false});
    } catch(failure){if(isCurrentCancellation())this.publish({cancelling:false,error:`取消测试失败：${String(failure)}`});}
  };
  close=():Promise<void>=>{
    if(this.closeTask)return this.closeTask;
    this.publish({closing:true,error:null});
    this.closeTask=(async()=>{
      // 已发出的创建可能还未返回 ID。等这次请求完成后关闭它。
      const test=this.test??await this.creationTask?.catch(()=>null);
      if(test)await this.session.closeAgentTest!(test.test_session_id);
      this.sendController?.abort();
      this.sendController=null;
      this.test=null;
      this.projection=new RunProjection();
      this.publish({input:'',sending:false,closing:false,cancelling:false,lastDraft:null,acceptedSendId:null});
    })().catch(failure=>{this.publish({closing:false,error:`结束测试失败：${String(failure)}`});throw failure;}).finally(()=>{this.closeTask=null;});
    return this.closeTask;
  };
  dispose=()=>{void this.close().catch(()=>{});};
}
