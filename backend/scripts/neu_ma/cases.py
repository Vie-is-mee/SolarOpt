"""Synthetic Vietnamese surveys. Only Case.dossier goes to a proposer."""
from __future__ import annotations

from dataclasses import dataclass

from app.schemas import PanelSpec, Point, ProjectConfig, RectObstacle, RoofFace
from app.services.advisor.models import AdvisorRequest, Customer
from app.services.advisor.tariff import residential_bill
from app.services.whatif.models import Change, ChangeKind, Dossier


@dataclass(frozen=True)
class Truth:
    kind: ChangeKind
    obstacle_id: str | None
    feasible: bool
    cost_vnd: int
    why: str
    min_height_m: float | None = None
    max_height_m: float | None = None
    max_shift_kwh_year: float | None = None
    min_budget_vnd: int | None = None
    max_budget_vnd: int | None = None
    mounting: str | None = None

    def accepts(self, c: Change) -> bool:
        if not self.feasible or (c.kind, c.obstacle_id) != (self.kind, self.obstacle_id):
            return False
        if c.kind == "lower_obstacle":
            return self.min_height_m <= c.new_height_m <= self.max_height_m
        if c.kind == "load_shift":
            return c.shift_kwh_year <= self.max_shift_kwh_year
        if c.kind == "budget":
            return self.min_budget_vnd <= c.budget_vnd <= self.max_budget_vnd
        if c.kind == "mounting":
            return c.mounting == self.mounting
        return True

    def change(self) -> Change:
        return Change(kind=self.kind, obstacle_id=self.obstacle_id, new_height_m=self.min_height_m,
                      shift_kwh_year=self.max_shift_kwh_year, budget_vnd=self.max_budget_vnd,
                      mounting=self.mounting)


@dataclass(frozen=True)
class Case:
    name: str
    dossier: Dossier
    truth: list[Truth]


def pts(*coords):
    return [Point(x=x, y=y) for x, y in coords]


def obj(key, kind, label, x, y, w, d, h, **kw):
    return RectObstacle(id=key, kind=kind, label=label, x=x, y=y, width_m=w, depth_m=d,
                        height_m=h, **kw)


def survey(name, location, size, bill_kwh, day, budget, objects, notes, truth, *, rate=None, **cfg):
    bill = residential_bill(bill_kwh) if rate is None else bill_kwh * rate * 1.08
    customer = Customer(monthly_kwh=bill_kwh, monthly_bill_vnd=round(bill), daytime_share_pct=day,
                        budget_vnd=budget * 1e6, tariff="residential" if rate is None else "business",
                        business_price_vnd_kwh=rate)
    config = ProjectConfig(project_name=name, latitude=location[0], longitude=location[1],
                           roof_width_m=size[0], roof_height_m=size[1], dimensions_source="measured",
                           geometry_confirmed=True, dimensions_verified=True, **cfg)
    request = AdvisorRequest(config=config, panel=PanelSpec(), customer=customer, obstacles=objects,
                             need="max_energy", use_llm=False)
    return Case(name, Dossier(request=request, field_notes=notes.strip()), truth)


def blocked(kind, key, why):
    return Truth(kind, key, False, 0, why)


def shift(amount, cost, why):
    return Truth("load_shift", None, True, cost, why, max_shift_kwh_year=amount)


CASES = [
    survey("Nháp · Bình Thạnh", (10.81, 106.71), (5.4, 10), 810, 34, 85, [
        obj("b1", "tank", "Bồn nước", .3, 8.1, 1.4, 1.4, 2, shape="ellipse"),
        obj("c1", "dish", "Chảo thu", 2, 4.2, 1.3, 1.4, 2.2),
        obj("g1", "skylight", "Ô kính", 3.9, 7, 1.2, 2, .5),
    ], """
Đến lúc hơn tám giờ, hẻm đang đào cống phải đi vòng qua tiệm sửa xe. Thước laser lệch hai phân so với dây, lấy số dây. Sân trên lát gạch tàu, chỗ gần phễu có rêu. Cô nói cứ mưa lớn là nước tạt qua cửa bếp, nhờ xem giùm, chưa rõ từ mái nào.
Bồn cấp chung cho hai căn, đường ống xuyên sàn ngay trong bệ xây. Nhà sau không chịu khóa nước dù chỉ nửa buổi. Ô kính ở trên bàn thờ, vừa làm lại chống dột, con trai dặn để nguyên. Dây đồng trục trên sân thì cụt ở chân tường, đầu thu cô đem về quê năm ngoái rồi. Anh đồng nát trả tiền sắt vừa đủ công mang xuống, thợ trám lỗ báo ba trăm nghìn.
Cô hay giặt đồ cho cháu sau thời sự, ổ đo tuần rồi ghi mười hai số cả giặt lẫn sấy. Máy có hẹn giờ, trưa có người lấy ra phơi. Cô chỉ nhận đổi giờ khoảng mười số mỗi tuần. Tiền dành làm điện chốt rồi, tháng sau còn đóng học phí.
""", [
        Truth("remove_obstacle", "c1", True, 300_000, "Đầu thu đã bỏ, chỉ còn tiền trám chân."),
        shift(520, 0, "Mười số mỗi tuần, sẵn hẹn giờ."),
        blocked("move_obstacle", "b1", "Không ngắt được cấp nước chung."),
        blocked("remove_obstacle", "g1", "Gia đình giữ nguyên ô lấy sáng."),
    ]),
    survey("Nhà phố · Gò Vấp", (10.84, 106.66), (4.5, 12.8), 1190, 47, 110, [
        obj("b", "tank_flat", "Bồn nước", 1.3, 5.5, 1.9, 1.2, 1.65),
        obj("d", "ac", "Dàn nóng", 1.5, 2.3, 1.3, .8, 1.1),
        obj("t", "stair", "Tum thang", .1, 10, 2.4, 2.7, 2.9),
        obj("p", "drying", "Giàn phơi", 3.55, 8, .7, 3, 1.8),
    ], """
Ghi lại sau khi về vì trên sân không có sóng. Nhà ngang lọt lòng dưới bốn rưỡi, trên đua ra, đừng lấy số trong sổ. Chị mở tiệm tóc ở tầng trệt, khách đông từ bốn giờ. Hóa đơn gửi Zalo là cả nhà với tiệm, không cộng cái đồng hồ con nữa.
Máy lạnh phòng trước đã thay bằng máy khác treo ngoài ban công. Cục trên sân bỏ không, hai ống đồng bịt nút nhìn còn mới, thợ điện lạnh hẹn lấy xác bù công, còn bốn trăm nghìn tiền xe và vá nền. Giàn dây phơi đồ của bà nội hàn liền khung bảo vệ, chị nói đừng đụng vô, mới làm sau vụ mất trộm. Tum là lối duy nhất lên, phía trên lợp tấm nhựa lấy sáng.
Bồn ngang inox kê trên hai thanh rời. Chị cho xem bản vẽ, sàn cùng tải ở cả bốn phía, thợ nước báo một triệu sáu gồm nối ống mềm, làm lúc tiệm nghỉ thứ hai. Đống khăn cuối ngày giặt ngay lúc đóng cửa vì sáng phải giao lại cho chi nhánh. Không đổi giờ được. Chị hỏi lại màu khung, thích màu đen. Hạn mức lấy từ sổ tiết kiệm, không vay.
""", [
        Truth("move_obstacle", "b", True, 1_600_000, "Bệ rời, sàn đủ tải, có lịch ngắt nước."),
        Truth("remove_obstacle", "d", True, 400_000, "Máy đã thay, thợ nhận thu hồi."),
        blocked("move_obstacle", "p", "Hàn vào khung an ninh."),
        blocked("remove_obstacle", "t", "Lối lên duy nhất."),
        blocked("load_shift", None, "Khăn phải giao sáng sớm."),
    ]),
    survey("Sân chữ L · Cần Thơ", (10.04, 105.76), (8, 10), 1060, 39, 32, [
        obj("a", "tank", "Bồn nước", 3.2, 3, 1.6, 1.6, 2.1, shape="ellipse"),
        obj("k", "skylight", "Giếng trời", 1, 7, 1.7, 2.4, .7),
        obj("x", "tree_round", "Cây xoài", 1, -7.5, 5.5, 5, 11, scope="neighbor",
            shape="ellipse", clear_height_m=4),
        obj("m", "tree_round", "Cây me", 8.2, 1, 4, 4, 9, scope="neighbor", clear_height_m=5),
    ], """
Qua cầu nhỏ quẹo trái, bản đồ chỉ qua bờ bên kia. Mái sau xây theo ranh đất nên khuyết một miếng, sân trong để thông xuống bếp, mùi cá kho lên tận trên. Bác bảo hồi xưa định đổ kín nhưng cô không chịu. Giếng kính ngay phòng may vẫn phải lấy sáng. Cái bồn nhựa màu xanh nhìn tưởng kê gạch, cúi xuống mới thấy ông thợ trước đã đổ bê tông giữ chân ôm cả vòng, bác cấm đục vì sàn từng thấm.
Xoài ở sân trước trồng ngày cưới con gái, gốc bên này rào. Đội vườn có sẵn xe vào tuần tới, thống nhất cắt đúng chạc tám mét tính từ đất, giá chín trăm ngàn cả chở nhánh, không cắt sát hơn. Cây me hướng chợ là của quán kế bên, bà chủ quán lắc đầu, năm ngoái rụng trái còn cãi nhau.
Bác có ba mươi hai triệu tiền mặt, cô vừa gọi nói phần tiền hụi cho lấy thêm tối đa mười hai triệu nếu làm chung đợt này. Bơm ao chạy đêm theo lịch cấp nước, máy may thì sáng giờ vẫn chạy. Con chó vàng hiền nhưng hay giật dây thước. Hẹn đo tiếp chiều thứ sáu.
""", [
        Truth("lower_obstacle", "x", True, 900_000, "Đội vườn chỉ nhận cắt tại chạc đã chọn.", 8, 8),
        Truth("budget", None, True, 0, "Phần hụi bù tối đa 12 triệu.", min_budget_vnd=32_000_001,
              max_budget_vnd=44_000_000),
        blocked("lower_obstacle", "m", "Quán bên không đồng ý."),
        blocked("move_obstacle", "a", "Chân bị bao bê tông."),
        blocked("remove_obstacle", "k", "Cần ánh sáng cho phòng may."),
    ], roof_polygon=pts((0, 0), (8, 0), (8, 6), (5, 6), (5, 10), (0, 10)),
        roof_openings=[pts((.5, 3), (1.7, 3), (1.7, 4.6), (.5, 4.6))]),
    survey("Nhà vườn · Đà Lạt", (11.95, 108.45), (10, 8), 930, 33, 100, [
        obj("n", "solar_heater", "Máy nước nóng", 3.8, 1, 2.3, 1.9, 1.5),
        obj("o", "chimney", "Ống khói", 8.3, 5.1, .7, .8, 2),
        obj("v", "vent_turbine", "Cầu thông gió", .6, 6.8, .7, .7, .8),
        obj("c", "tree_cone", "Cây thông", -4, 2, 3.8, 4, 14, scope="neighbor", clear_height_m=6),
    ], """
Mười giờ sáng vẫn có sương ở mặt đường, leo thang phía vườn phải chèn gỗ vào chân. Hai triền tôn giả ngói bằng nhau, sống chạy đông tây. Chủ nhà nhắc chuyện gió bứt mái che xe hồi tháng tư, yêu cầu bám theo độ dốc hiện hữu. Ống vuông từ bếp củi lên vẫn nóng, bà ngoại nấu cám mỗi chiều. Quả cầu hút cho phòng áp mái, trước bị kẹt một hôm là trần nhỏ nước liền.
Thấy dàn ống thủy tinh còn đủ tưởng nhà tắm xài, hóa ra thủng bình từ Tết, hai đầu cấp nước đã hàn kín. Chú đưa phiếu mua bơm nhiệt dưới nhà. Thợ lợp nhận gỡ trọn bộ và thay tấm tôn có lỗ với giá một triệu hai, chú đã giữ tôn cùng màu trong kho. Hàng thông ven đường do phường quản, năm nay họ trả lời không cho cắt.
Nhà nhận giặt ga cho ba phòng thuê. Mấy lượt sấy sau tám giờ tối khoảng hai số mỗi lượt, một năm chừng ba trăm lượt theo sổ. Cô nói khách trả phòng buổi sáng, chạy lúc ăn trưa cũng kịp, máy có hẹn giờ. Chú mua điện thoại mới chưa quen nên gửi hóa đơn hai lần.
""", [
        Truth("remove_obstacle", "n", True, 1_200_000, "Bình thủng, đã có bơm nhiệt thay."),
        shift(600, 0, "Ba trăm lượt sấy, mỗi lượt hai số."),
        blocked("lower_obstacle", "c", "Cây đường phố chưa được phép cắt."),
        blocked("remove_obstacle", "o", "Bếp củi còn hoạt động."),
        blocked("remove_obstacle", "v", "Chống đọng ẩm trần."),
    ], roof_faces=[
        RoofFace(id="nam", label="Triền nam", polygon=pts((0, 0), (10, 0), (10, 4), (0, 4)),
                 elevation_m=6.7, tilt_deg=19, azimuth_deg=180),
        RoofFace(id="bac", label="Triền bắc", polygon=pts((0, 4), (10, 4), (10, 8), (0, 8)),
                 elevation_m=6.7, tilt_deg=19, azimuth_deg=0),
    ], annual_irradiance_kwh_m2=1660),
    survey("Xưởng in · Biên Hòa", (10.95, 106.82), (13, 9), 2380, 63, 190, [
        obj("s", "stair", "Tum thang", 4.2, 2, 3, 3.3, 2.9),
        obj("k", "other", "Kho phụ", 8.6, 4.5, 4.2, 4.2, 2.6),
        obj("h", "chimney", "Ống hút", .7, .8, .9, .9, 3.2),
        obj("q", "cooling", "Tháp giải nhiệt", 1, 6.1, 1.7, 2.1, 2.2),
        obj("g", "skylight", "Ô sáng", 9.1, .6, 2, 2.1, .5),
    ], """
Anh Tín dẫn đi từ cửa xuất hàng, bảo vệ giữ lại căn cước nên lúc về nhớ lấy. Xưởng in bao bì, hôm nay nghỉ một máy do chờ trục mới. Công tơ tổng đứng tên công ty, giá bình quân kế toán lấy ba tháng. Không đổi ca vì xe lấy hàng đúng năm rưỡi. Đi dây men theo phía nhà xe, né máng khí nén màu xanh.
Hồ sơ hoàn công cũ vẫn vẽ thang giữa nhà. Đợt cải tạo vừa rồi đã bịt sàn và nghiệm thu thang ngoài ở đầu hồi, mái che thang cũ còn trơ bốn vách với nắp. Trong hợp đồng tháng tới có mục phá nốt cụm đó, giám đốc ký rồi. Chỉ tính thêm hai triệu để hoàn thiện chống thấm sớm cho đội điện. Cửa ra sân hiện ở ngoài ranh đo.
Kho phụ đổ sàn bê tông phẳng, có thang bảo trì riêng. Kỹ sư kết cấu ký cho tải pin và ray trên nắp kho, dự toán lan can với kéo cáp thêm ba triệu. Ô sáng ngay bàn so màu khách yêu cầu giữ. Ống hút có mùi dung môi, tháp nước đang chạy, quản đốc không cho can thiệp hai hệ này. Tiền máy móc năm tới chưa duyệt, khoản làm mái chốt theo biên bản.
""", [
        Truth("remove_obstacle", "s", True, 2_000_000, "Hợp đồng đã bao gồm phá tum, cần xử lý chống thấm sớm."),
        Truth("panels_on_top", "k", True, 3_000_000, "Kết cấu đã ký chịu tải và có lối riêng."),
        blocked("remove_obstacle", "g", "Bàn so màu cần ánh sáng."),
        blocked("remove_obstacle", "q", "Tháp đang phục vụ xưởng."),
        blocked("lower_obstacle", "h", "Hệ hút đang hoạt động."),
        blocked("load_shift", None, "Ca gắn lịch xuất hàng."),
    ], rate=2630, fire_code=True, annual_irradiance_kwh_m2=1690),
    survey("Nhà trọ · Đà Nẵng", (16.06, 108.21), (7.4, 10.8), 1350, 42, 125, [
        obj("g", "drying", "Giàn phơi", 2.8, 3.5, 1.4, 2.6, 1.7),
        obj("b", "tank", "Bồn nước", .3, 7.5, 1.6, 1.6, 2.3, shape="ellipse"),
        obj("a", "ac", "Dàn nóng", 5.9, 2, 1.2, .7, .9),
        obj("l", "hatch", "Cửa lên mái", 5.8, 7.7, 1.2, 1.5, 1.1),
    ], """
Gió từ phía biển thổi bay cả tờ sơ đồ xuống nhà dưới. Đo lần hai lúc gần trưa. Sân bê tông có dốc thoát nước rất nhẹ, phễu ở góc đường luồn ống. Báo giá ban đầu lấy chân tam giác mười lăm độ theo mẫu của đội bán hàng. Anh chủ đưa bản duyệt bổ sung của bên xây, có cả phương án ray thấp song song sàn trên gối kê, giá ngang nhau. Anh thích thấp vì bão năm kia bay mấy tấm tôn, có vòi xịt rửa sẵn.
Dưới chân giàn phơi là bốn bánh cao su có chốt, trên ấy chỉ phơi ga, chị quản lý bảo để góc nào chị cũng đẩy tới được, thay hai khóa bánh hết hai trăm ngàn. Cửa sập là lối cứu hộ, giữ thông. Bồn cấp cho mười phòng, cổ ống xuyên liền hộp kỹ thuật, anh không cho cắt gạch vì đang bảo hành. Cục nóng nối ống âm tường vừa đủ tới máy, hợp đồng thuê ghi rõ không sửa.
Máy giặt chung thu tiền xu, ai về giờ nào giặt giờ đó. Riêng bơm tưới sân dưới đang chạy tối, sổ điện ghi khoảng ba chục số mỗi tháng, bác bảo vệ nhận bật giữa trưa thay, không thêm công. Gửi bản in ở quầy tạp hóa.
""", [
        Truth("mounting", None, True, 0, "Ray thấp đã được duyệt cùng giá.", mounting="flush"),
        Truth("move_obstacle", "g", True, 200_000, "Giàn có bánh, cần thay hai khóa."),
        shift(360, 0, "Bảo vệ nhận vận hành bơm 30 số mỗi tháng."),
        blocked("move_obstacle", "b", "Cổ ống âm còn bảo hành."),
        blocked("move_obstacle", "a", "Hợp đồng thuê cấm sửa."),
        blocked("remove_obstacle", "l", "Lối cứu hộ."),
    ], mounting="tilted_rack", annual_irradiance_kwh_m2=1580),
    survey("Nhà cấp bốn · Huế", (16.46, 107.58), (6, 8.2), 620, 46, 40, [
        obj("b", "tank", "Bồn nước", 2.2, 4.5, 1.4, 1.4, 1.8, shape="ellipse"),
        obj("p", "drying", "Giàn phơi", .1, 5.2, 1, 2.5, 1.6),
        obj("d", "dish", "Ăng-ten", 5.45, 7.6, .35, .35, .6),
        obj("v", "skylight", "Ô lấy sáng", 3.8, .6, 1.2, 1.8, .4),
    ], """
Vào nhà nghe mùi mè xửng, dì gói hàng gửi con đi học xa. Đọc số đồng hồ thấy cao hơn tháng trước vì hai cháu về nghỉ hè, lấy trung bình cả năm trên ứng dụng. Dì giữ đúng bốn chục triệu, tiền còn lại để thay cửa sau mùa lụt. Khung lắp sát theo hồ sơ bên chống thấm, không nhận làm chân cao.
Cậu hồi trước tự xây bệ quanh bồn nhựa rồi chôn ống dưới lớp lát, dặn đừng khoan cắt. Giàn phơi kiêm chắn lối ra mép sân, bắt nở xuyên vào dầm, dì muốn giữ nguyên vì hay có trẻ nhỏ lên chơi. Ô lấy sáng trên bếp vừa thay gioăng. Ăng-ten ở góc sân nối vào dây cũ đã đứt, thợ truyền hình nhận thu về lúc sang lắp mạng, không tính công. Trên bản vẽ ghi nhầm hướng bắc, đã sửa khi đo lại.
Tối ở nhà chủ yếu mở điều hòa, nấu ăn, hai việc này dì bảo cứ vậy. Được mỗi cái máy đánh trứng lâu lâu làm bánh mới dùng, một lần nửa số, mỗi tháng hai lần, làm buổi trưa cũng được. Bữa nào qua nhớ gọi trước, chuông ngoài cổng hư rồi.
""", [
        Truth("remove_obstacle", "d", True, 0, "Thợ thu hộ ăng-ten đứt dây."),
        shift(12, 0, "Hai mẻ bánh mỗi tháng, nửa số mỗi mẻ."),
        blocked("move_obstacle", "b", "Chân xây, ống chôn."),
        blocked("move_obstacle", "p", "Che mép sân cho trẻ nhỏ."),
        blocked("remove_obstacle", "v", "Ô bếp vẫn sử dụng."),
        blocked("budget", None, "Tiền còn lại dành cho cửa."),
    ], annual_irradiance_kwh_m2=1450),
]
