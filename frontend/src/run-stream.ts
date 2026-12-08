import type {RunFrame} from './backend-client.ts';
import {StreamObservationError} from './observation-recovery.ts';
import {RunProtocolError} from './run-protocol.ts';
import {RunProjection,terminalRun} from './run-projection.ts';

/** 将一次发送或观察的 SSE 更新合并到所属会话，并核对流结束时的 Run 状态。 */
export class RunStream {
  runId:string|null=null;
  hasFailed=false;

  constructor(private projection:RunProjection,private targetRunId?:string) {}

  receive(frame:RunFrame):boolean {
    if(frame.event==='metadata'){
      const isFirstMetadata=this.runId===null;
      if(isFirstMetadata&&this.targetRunId)this.projection.resetPreview(this.targetRunId);
      this.projection.metadata(frame.data);
      this.runId=frame.data.run_id;
      return isFirstMetadata;
    }
    if(frame.event==='error'){
      this.hasFailed=true;
      throw new StreamObservationError(frame.data);
    }
    if(!this.runId)throw new RunProtocolError('事件流缺少有效运行身份',frame.data);
    if(frame.event==='event')this.projection.mergeEvent(this.runId,frame.data);
    else this.projection.delta(this.runId,frame.data);
    return false;
  }

  finish():boolean {
    if(!this.runId)throw new RunProtocolError('事件流结束前未收到有效运行身份。',null);
    const run=this.projection.run;
    return !this.hasFailed&&run?.run_id===this.runId&&(run.status==='interrupted'||terminalRun(run));
  }
}
