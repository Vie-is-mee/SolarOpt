import type {PlacedPanel,RobustAuditResult} from '../studioTypes'
import {formatRatePct,formatSignedNumber,formatSignedPp,solverStatusLabel,summarizeRobustDelta,worstCaseFeasibilityNote} from '../robustAudit'
import {Icon} from './Icon'

const nf=new Intl.NumberFormat('vi-VN',{maximumFractionDigits:1})
const n0=new Intl.NumberFormat('vi-VN',{maximumFractionDigits:0})

type RobustAuditPanelProps={
  audit:RobustAuditResult|null
  busy:string|null
  disabled:boolean
  onRun:()=>void
  onApplyPanels:(panels:PlacedPanel[])=>void
}

export function RobustAuditPanel({audit,busy,disabled,onRun,onApplyPanels}:RobustAuditPanelProps){
  const running=busy==='Phân tích độ bền Max-Min'
  const summary=audit?summarizeRobustDelta(audit):null
  const questions=audit?.ranked_questions||[]
  const triggers=audit?.review_triggers||[]
  const caveats=audit?.caveats||[]

  return (
    <section className="card">
      <div className="card-heading">
        <div className="card-title">
          <span className="card-icon"><Icon name="shield" size={18}/></span>
          <div>
            <h3>Phân tích độ bền đa kịch bản (Max-Min)</h3>
            <p>So sánh bố trí danh nghĩa (R0) với bố trí tối ưu trường hợp xấu nhất (R2) trên cùng đồ thị xung đột, kiểm định giữ cố định bố trí qua 8 kịch bản thiết kế và 12 kịch bản ngoài mẫu.</p>
          </div>
        </div>
        <button type="button" className="button secondary small" aria-busy={running} disabled={!!busy||disabled} onClick={onRun}>
          {running?'Đang chạy Max-Min…':audit?'Chạy lại phân tích':'Chạy phân tích Max-Min'}
        </button>
      </div>

      {!audit||!summary?(
        <>
          <p className="empty-note">Chưa chạy phân tích Max-Min cho đầu vào hiện tại. Kết quả chỉ xuất hiện sau khi chạy bộ giải đa kịch bản thật trên máy chủ.</p>
          <p className="muted-note">Phạm vi sàng lọc sơ bộ (DRAFT_RESEARCH): đánh giá bố trí cố định trên kịch bản nhiễu tổng hợp; không tự tối ưu lại để làm đẹp kết quả.</p>
        </>
      ):(
        <>
          <p className="stress-summary">
            <span className={`badge ${summary.statusTone}`}>
              {summary.needsEngineerReview?'Cần kỹ sư rà soát (ASK_ENGINEER)':'Đạt ngưỡng sàng lọc sơ bộ'}
            </span>{' '}
            <span className="badge neutral">{audit.scope}</span>{' '}
            · {n0.format(audit.n_candidates)} vị trí ứng viên · {n0.format(audit.n_conflict_edges)} cạnh xung đột · {audit.design_scenario_count} thiết kế + {audit.heldout_scenario_count} ngoài mẫu
          </p>

          <div className="table-scroll">
            <table>
              <caption>So sánh ghép cặp R0 danh nghĩa và R2 bền vững Max-Min (cùng tập ứng viên &amp; ràng buộc cứng)</caption>
              <thead>
                <tr>
                  <th scope="col">Chỉ tiêu</th>
                  <th scope="col">R0 · Danh nghĩa</th>
                  <th scope="col">R2 · Bền vững Max-Min</th>
                  <th scope="col">Chênh lệch / Ghi chú</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Trạng thái CP-SAT</td>
                  <td>{solverStatusLabel(audit.nominal.raw_status)}</td>
                  <td>{solverStatusLabel(audit.robust_maxmin.raw_status)}</td>
                  <td>{n0.format(audit.nominal.solve_ms)} ms / {n0.format(audit.robust_maxmin.solve_ms)} ms</td>
                </tr>
                <tr>
                  <td>Số tấm pin</td>
                  <td>{n0.format(audit.nominal.panel_count)} tấm</td>
                  <td>{n0.format(audit.robust_maxmin.panel_count)} tấm</td>
                  <td>{formatSignedNumber(summary.panelDelta,'tấm')}</td>
                </tr>
                <tr>
                  <td>Sản lượng danh nghĩa</td>
                  <td>{nf.format(audit.nominal.nominal_energy_kwh)} kWh/năm</td>
                  <td>{nf.format(audit.robust_maxmin.nominal_energy_kwh)} kWh/năm</td>
                  <td>Chi phí độ bền: {nf.format(audit.robust_maxmin.price_of_robustness_pct)}%</td>
                </tr>
                <tr>
                  <td>Khả thi cứng ({audit.design_scenario_count} kịch bản thiết kế)</td>
                  <td>{formatRatePct(audit.nominal.design_hard_feasible_rate)}</td>
                  <td>{formatRatePct(audit.robust_maxmin.design_hard_feasible_rate)}</td>
                  <td>{formatSignedPp(summary.designDeltaRate)}</td>
                </tr>
                <tr>
                  <td>Khả thi cứng ({audit.heldout_scenario_count} kịch bản ngoài mẫu)</td>
                  <td>{formatRatePct(audit.nominal.heldout_hard_feasible_rate)}</td>
                  <td>{formatRatePct(audit.robust_maxmin.heldout_hard_feasible_rate)}</td>
                  <td>{formatSignedPp(summary.heldoutDeltaRate)}</td>
                </tr>
                <tr>
                  <td>Sản lượng xấu nhất (thiết kế)</td>
                  <td>{nf.format(audit.nominal.design_worst_case_kwh)} kWh/năm{audit.nominal.design_hard_feasible_rate<1?' (có vi phạm cứng)':''}</td>
                  <td>{nf.format(audit.robust_maxmin.design_worst_case_kwh)} kWh/năm{audit.robust_maxmin.design_hard_feasible_rate<1?' (có vi phạm cứng)':''}</td>
                  <td>{worstCaseFeasibilityNote(audit.nominal.design_hard_feasible_rate,audit.robust_maxmin.design_hard_feasible_rate,summary.designWorstDeltaKwh)}</td>
                </tr>
                <tr>
                  <td>Sản lượng xấu nhất (ngoài mẫu)</td>
                  <td>{nf.format(audit.nominal.heldout_worst_case_kwh)} kWh/năm{audit.nominal.heldout_hard_feasible_rate<1?' (có vi phạm cứng)':''}</td>
                  <td>{nf.format(audit.robust_maxmin.heldout_worst_case_kwh)} kWh/năm{audit.robust_maxmin.heldout_hard_feasible_rate<1?' (có vi phạm cứng)':''}</td>
                  <td>{worstCaseFeasibilityNote(audit.nominal.heldout_hard_feasible_rate,audit.robust_maxmin.heldout_hard_feasible_rate,summary.heldoutWorstDeltaKwh)}</td>
                </tr>
              </tbody>
            </table>
          </div>

          {summary.needsEngineerReview&&(
            <div className="stress-advice">
              <strong>
                Cổng rà soát kỹ sư — ASK_ENGINEER ({questions.length||triggers.length} hạng mục cần xác minh)
              </strong>
              {questions.length>0?(
                <ol>
                  {questions.map(q=>(
                    <li key={q.question_id}>
                      <span className={`badge ${q.criticality==='CRITICAL'?'red':q.criticality==='HIGH'?'amber':'neutral'}`}>{q.criticality}</span>{' '}
                      {q.prompt}{' '}
                      <small>(kịch bản chứng kiến: {q.scenario_witness_id})</small>
                    </li>
                  ))}
                </ol>
              ):(
                <p>Mã kích hoạt: {triggers.join(', ')||'ASK_ENGINEER'}.</p>
              )}
            </div>
          )}

          <div className="stress-reserve">
            <strong>Thử bố trí Max-Min (R2) lên bản vẽ hiện tại</strong>
            {summary.canApplyRobustLayout?(
              <>
                <p>
                  Đưa {n0.format(audit.robust_panels.length)} tấm của phương án R2 lên bản vẽ; máy chủ sẽ tự đo lại sản lượng, bóng che và chạy lại toàn bộ kiểm tra hình học cho từng tấm. Có thể nhấn Ctrl+Z để hoàn tác về bố trí trước đó.
                </p>
                <button
                  type="button"
                  className="button secondary"
                  disabled={!!busy||disabled}
                  onClick={()=>onApplyPanels(audit.robust_panels)}
                >
                  Áp dụng thử bố trí Max-Min lên bản vẽ ({n0.format(audit.robust_panels.length)} tấm)
                </button>
              </>
            ):(
              <p className="muted-note">
                Bộ giải R2 không tìm được bố trí khác rỗng thỏa đồng thời toàn bộ ràng buộc cứng trên {audit.design_scenario_count} kịch bản thiết kế. Hãy xác minh lại kích thước mái, vật cản hoặc khoảng lùi trước khi áp dụng.
              </p>
            )}
          </div>

          {caveats.map((text,i)=>(
            <p className="muted-note" key={i}>{text}</p>
          ))}
        </>
      )}
    </section>
  )
}
