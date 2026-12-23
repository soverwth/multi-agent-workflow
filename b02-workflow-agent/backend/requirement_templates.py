from __future__ import annotations

import re


_DOMAINS = (
    ("video", ("短视频", "视频分享", "视频发布")),
    ("game", ("小游戏", "翻牌", "闯关游戏", "休闲游戏", "puzzle game")),
    ("chat", ("微信", "聊天", "交友", "社交", "即时消息", "即时通讯", "通讯")),
    ("lost", ("失物", "招领", "物品", "认领")),
    ("booking", ("预约", "设备", "借用", "实验室", "会议室")),
    ("shopping", ("购物", "商城", "电商", "shopping")),
)
_ACCEPTANCE_LABEL = re.compile(r"^(?:验收(?:条件|标准|规则)?|接受标准)\s*[：:]\s*")
_ACCEPTANCE_TRIGGER = re.compile(r"如果|若|当|输入|提交|勾选|点击|发送|为空|缺少|失败|成功|超过|时|后")
_ACCEPTANCE_RESULT = re.compile(r"提示|显示|新增|添加|标记|保留|拒绝|允许|返回|增加|保持|恢复|翻回")
_EXCEPTION = re.compile(r"失败|拒绝|不匹配|为空|空标题|纯空格|超过|缺少|不足|不可")


def _domain(idea: str) -> str:
    text = re.sub(r"微信(?:小程序|登录|支付|授权|分享|通知)", "", idea.lower())
    if (re.search(r"agent|智能体", text) and re.search(r"调用|调度|路由|分派|匹配|选择", text)
            and re.search(r"查询|检索|搜索|问答", text)):
        return "agent_query"
    if "笔记" in text and "笔记本电脑" not in text:
        return "notes"
    title = re.split(r"[。！？；;：:\n]", text, maxsplit=1)[0]
    return next(
        (name for scope in (title, text) for name, terms in _DOMAINS if any(term in scope for term in terms)),
        "",
    )


def _user_acceptance(*sections: str) -> list[str]:
    checks: list[str] = []
    for section in sections:
        in_acceptance = False
        for part in re.findall(r"[^。！？?；;\n]+[。！？?]?", section):
            if part.endswith(("？", "?")):
                continue
            line = re.sub(r"^\s*(?:[-*•]\s*|\d+[.、)）]\s*)?", "", part.rstrip("。！")).strip()
            label = _ACCEPTANCE_LABEL.match(line)
            if label:
                in_acceptance = True
                line = line[label.end():].strip()
            elif re.match(r"^(?:约束|范围|非功能|待确认|目标)\s*[：:]", line):
                in_acceptance = False
            if line and not line.startswith(("是否", "待定", "待确认", "请确认")) and (
                in_acceptance or (len(line) >= 5 and _ACCEPTANCE_TRIGGER.search(line) and _ACCEPTANCE_RESULT.search(line))
            ):
                checks.append(line)
    return list(dict.fromkeys(checks))


def _field(name: str, label: str, kind: str = "string", *, required: bool = True) -> dict:
    return {"name": name, "label": label, "type": kind, "required": required}


def _requirement(title, description, actor, *, before, steps, failures, checks, fields=(), returns=(), priority="Must"):
    return {
        "title": title, "description": description, "actor": actor, "priority": priority,
        "preconditions": list(before), "main_flow": list(steps), "exception_flows": list(failures),
        "acceptance": list(checks), "input_fields": list(fields), "output_fields": list(returns),
    }


def default_scope_question(idea: str) -> str:
    return f"对于“{idea}”，本轮最小可发布范围必须包含哪三类用户操作？"


def local_proposal(idea: str, constraints: str, feedback: list[str]) -> dict:
    """Describe the proposed product, not the workflow engine generating it."""
    rows, scope = local_requirements(idea, constraints, feedback=feedback)
    titles = [row["title"] for row in rows]
    proposal = {
        "summary": "建议首期流程为" + " → ".join(titles) + "。",
        "scope_in": titles,
        "validation_plan": ["逐项执行成功和异常用例，核对实际输出、失败提示与数据是否发生变化。"],
    }
    if _domain(idea) == "agent_query":
        proposal["architecture"] = {
            "frontend": "查询页负责提交任务、显示候选能力和匹配依据，按查询编号更新状态和结果。",
            "backend": "路由服务从能力目录筛选可用 Agent，通过统一适配器调用选中的服务，区分超时、失败与空结果。",
            "storage": "能力目录保存 Agent 编号、能力描述和启用状态。查询内容只在当前会话中使用。",
            "api": "提交查询返回查询编号与候选项，确认候选后按编号读取处理状态、来源与结果。",
        }
        proposal["validation_plan"] = ["准备两种能力不同的测试 Agent，覆盖唯一命中、多项命中、无匹配、超时与迟到响应。"]
    elif _domain(idea) == "notes" and "离线" in idea:
        proposal["summary"] = "在本机保存笔记，按正文关键词检索。保存和读取均不依赖网络。"
    if feedback:
        proposal["user_context"] = feedback
    return proposal


def _query_requirements(idea: str) -> tuple[list[dict], dict]:
    client = "桌面端" if re.search(r"桌面|电脑|pc端", idea.lower()) else "查询端"
    actor = f"{client}用户"
    query = _field("query", "任务描述")
    agent = _field("agent_id", "选中的 Agent 编号")
    request = _field("request_id", "查询编号")
    rows = [
        _requirement(f"在{client}提交查询任务", "输入自然语言任务，提交后可查看本次查询的处理状态。", actor,
                     before=(f"已打开{client}查询页。",),
                     steps=("输入任务描述并提交。", "校验输入，为有效请求分配查询编号并显示匹配状态。"),
                     failures=("输入为空或只有空格时，提示填写任务描述，焦点返回输入框。",),
                     checks=("提交有效描述后显示本次查询编号和处理中状态。", "空白输入不会创建查询或调用 Agent。"),
                     fields=(query,), returns=(request, _field("status", "处理状态"))),
        _requirement("按任务需求匹配 Agent", "根据任务意图与可用能力选择处理本次查询的 Agent，并展示匹配依据。", actor,
                     before=("已登记至少两种能力不同的查询 Agent，且可读取其可用状态。",),
                     steps=("读取任务描述，匹配已启用的能力。", "唯一命中时选中该 Agent，多项命中时列出候选及能力说明供用户选择。"),
                     failures=("没有匹配项时说明可用能力，保留原文供修改，不向无关 Agent 发送请求。",),
                     checks=("用两条分别唯一匹配不同能力的任务测试，选中的 Agent 编号应分别对应各自能力。",
                             "出现多个候选时，用户选择前不发起调用。", "所有候选都不可用时显示无匹配提示，调用次数为零。"),
                     fields=(query,), returns=(agent, _field("reason", "匹配依据"))),
        _requirement("调用选中的 Agent 并查看结果", "将当前任务交给选中的 Agent，按查询编号关联返回内容和来源。", actor,
                     before=("已确定可用的目标 Agent。",),
                     steps=("向目标 Agent 发送任务和查询编号。", "返回后展示原问题、处理方和结果，区分有结果与无匹配数据。"),
                     failures=("超时或调用失败时标明失败原因并保留输入，允许重试。", "已失效请求的迟到响应不覆盖当前结果。"),
                     checks=("使用已知响应的两个 Agent 分别执行查询，结果内容、来源和查询编号均与对应请求一致。",
                             "空结果显示未找到数据，不能沿用上一条结果。", "模拟超时后可重试，旧请求晚到时仍显示重试结果。"),
                     fields=(request, agent, query), returns=(_field("result", "查询结果"), agent, request)),
    ]
    return rows, {
        "goals": [f"用户在{client}输入任务，由平台按能力选择并调用 Agent，查看可追溯的查询结果。"],
        "out_of_scope": ["首版只处理查询，不执行对外写入、删除或跨 Agent 串联任务。"],
        "nonfunctional": ["只向选定的 Agent 转发当前任务，客户端不接触服务端调用凭据。"],
    }


def local_requirements(
    idea: str, constraints: str = "", *, feedback: list[str] | None = None
) -> tuple[list[dict], dict]:
    """按可识别的业务类型提供初版流程，无法确定的使用范围留在待确认项中。"""
    domain = _domain(idea)
    user_checks = _user_acceptance(idea, constraints, *(feedback or []))
    scope: dict = {}
    if domain == "agent_query":
        rows, scope = _query_requirements(idea)
    elif domain == "notes":
        rows = [
            _requirement("创建与编辑笔记", "记录笔记正文，保存后可以重新打开并继续编辑。", "笔记使用者",
                         before=("已打开笔记列表。",), steps=("新建笔记并输入正文。", "保存后从列表重新打开笔记并修改。"),
                         failures=("保存失败时保留未提交内容并提示重试。",),
                         checks=("保存后重新打开，正文与输入一致。", "编辑后再次保存，原笔记更新且不产生重复条目。"),
                         fields=(_field("content", "笔记正文"),), returns=(_field("note_id", "笔记编号"),)),
            _requirement("查找并阅读笔记", "在已保存的笔记中按关键词查找并打开匹配项。", "笔记使用者",
                         before=("已有保存的笔记。",), steps=("输入关键词。", "选择匹配项并查看完整正文。"),
                         failures=("没有匹配项时显示空状态，允许清除关键词。",),
                         checks=("结果仅包含正文命中关键词的笔记。", "清除关键词后恢复笔记列表。"),
                         fields=(_field("keyword", "关键词"),), returns=(_field("items", "笔记列表", "array"),)),
        ]
        if "离线" in idea:
            scope["nonfunctional"] = ["断网时可在本机保存、重启后查看和搜索笔记。"]
            rows[0]["acceptance"].append("断网保存后重启应用，仍能读取原文。")
    elif domain == "video":
        rows = [
            _requirement("发布短视频", "创作者可以上传视频、填写标题并发布。", "创作者",
                         before=("创作者已登录，已选择要上传的视频。",),
                         steps=("选择视频和填写标题。", "系统校验输入并保存视频。", "保存完成后生成可查看的发布记录。"),
                         failures=("文件无法读取或格式不支持时，显示原因并保留填写内容。", "上传失败时允许重试，失败的视频不进入公开列表。"),
                         checks=("有效视频发布后能按编号查询。", "不支持的文件无法发布。", "上传失败和重试期间公开列表不会出现重复记录。"),
                         fields=(_field("video_file", "视频文件", "object"), _field("title", "标题")),
                         returns=(_field("video_id", "视频编号"), _field("status", "发布状态"))),
            _requirement("浏览已发布视频", "观看者可在列表中浏览可见的视频。", "观看者",
                         before=("列表仅包含已发布且当前用户可见的视频。",),
                         steps=("打开视频列表。", "加载页面并显示标题和视频入口。", "有下一页时继续加载。"),
                         failures=("无视频时显示明确的空列表。", "加载失败时保留已显示的视频并提供重试。"),
                         checks=("列表不包含上传失败或已下架的视频。", "分页加载不重复显示同一编号。"),
                         fields=(_field("cursor", "下一页游标", required=False),),
                         returns=(_field("items", "视频列表", "array"), _field("next_cursor", "下一页游标", required=False))),
            _requirement("播放视频", "观看者可以播放可见的视频，并从播放失败中恢复。", "观看者",
                         before=("目标视频已发布且可访问。",),
                         steps=("打开视频详情。", "加载播放资源。", "开始播放，并允许暂停和继续。"),
                         failures=("资源无法加载时提示重试。", "视频已下架或无访问权限时显示不可用。"),
                         checks=("有效视频能播放、暂停并继续。", "不可访问的视频无法获得播放资源。"),
                         fields=(_field("video_id", "视频编号"),),
                         returns=(_field("playback_url", "播放资源地址"), _field("title", "标题"))),
            _requirement("下架自己的视频", "创作者可以下架自己已发布的视频。", "创作者",
                         before=("创作者已登录且拥有目标视频。",),
                         steps=("找到自己的发布记录。", "确认下架。", "系统更新状态并从公开列表移除。"),
                         failures=("操作其他人视频时拒绝并保留原状态。", "重复提交下架不生成新的状态变更。"),
                         checks=("下架记录仍可在本人列表查询。", "下架后公开列表和播放入口都不可见。"),
                         fields=(_field("video_id", "视频编号"),), returns=(_field("status", "发布状态"),), priority="Should"),
        ]
        scope["open_questions"] = ["首期允许的视频格式、时长、文件大小和观看权限需确认。"]
    elif domain == "game":
        rows = [
            _requirement("开始与重开游戏", "玩家可以开始一局游戏或重新开始。", "玩家",
                         before=("玩家已打开游戏页面。",),
                         steps=("开始游戏。", "显示本局初始状态。", "重开时按当前规则初始化。"),
                         failures=("页面无法初始化时显示失败原因并允许重试。",),
                         checks=("开始与重开均能进入可操作的初始状态。",)),
            _requirement("执行游戏操作与结算", "玩家可按已确认的规则操作并查看本局结果。", "玩家",
                         before=("游戏处于可操作状态。",),
                         steps=("接收本局操作。", "按当前规则更新进度或分数。", "达到结束条件后展示结果。"),
                         failures=("无效操作不推进本局状态。",),
                         checks=("规则允许的操作更新相应状态。", "结束时能查看本局结果。")),
        ]
        scope["open_questions"] = ["请确认本局的操作规则、结束条件及分数是否跨局保存。"]
    elif domain == "chat":
        rows = [
            _requirement("账号与资料", "用户可以安全注册、登录并管理个人资料。", "账号用户",
                         before=("用户具备已确认的注册或登录凭据。",),
                         steps=("提交凭据。", "校验成功后建立会话。", "在个人资料页查看允许展示的字段。"),
                         failures=("凭据错误、账号不可用或会话过期时拒绝访问。",),
                         checks=("成功登录能建立会话。", "错误凭据不会建立会话。", "他人不能修改本人资料。"),
                         fields=(_field("account", "账号"), _field("credential", "登录凭据")),
                         returns=(_field("user_id", "用户编号"), _field("session", "会话标识"))),
            _requirement("查找和添加联系人", "用户可以搜索、添加和管理联系人关系。", "已登录用户",
                         before=("账户会话有效。",), steps=("搜索允许被发现的用户。", "选择目标并提交添加。", "联系人列表显示当前关系状态。"),
                         failures=("目标不可见时按无结果处理。", "重复添加不新建关系。"),
                         checks=("搜索结果支持分页。", "重复提交只保留一条关系。"),
                         fields=(_field("query", "搜索内容"), _field("cursor", "分页游标", required=False))),
            _requirement("发送并读取消息", "联系人之间可以发送、接收并查看消息。", "会话参与者",
                         before=("双方有访问会话的权限。",), steps=("打开会话。", "发送消息。", "发送成功后在消息记录中显示。"),
                         failures=("消息为空时提示修改。", "发送失败时保留原文并提供重试。"),
                         checks=("成功发送的消息可在会话内查询。", "发送失败会显示可辨认的状态。"),
                         fields=(_field("conversation_id", "会话编号"), _field("content", "消息正文"))),
            _requirement("会话隐私与举报", "仅授权对象能访问会话，参与者可提交举报。", "会话参与者",
                         before=("举报者可访问目标消息。",), steps=("选择消息和举报原因。", "提交后显示举报编号或处理状态。"),
                         failures=("读取他人会话时返回拒绝。", "举报对象不存在时提示无法提交。"),
                         checks=("未授权用户不能读取会话。", "已受理的举报有可追溯记录。"),
                         fields=(_field("message_id", "消息编号"), _field("reason", "举报原因")), priority="Should"),
        ]
    elif domain == "lost":
        rows = [
            _requirement("发布失物信息", "发布者可以录入失物图片、位置与时间。", "发布者",
                         before=("发布者已登录。",), steps=("填写物品及发现地点和时间。", "提交后保存并显示发布记录。"),
                         failures=("缺少必要字段或时间无效时，指出需更正的位置。",),
                         checks=("缺失必填字段时不会新增记录。", "发布成功的记录可查询。"),
                         fields=(_field("title", "物品标题"), _field("location", "地点"), _field("found_at", "发现时间"), _field("images", "图片", "array", required=False))),
            _requirement("搜索物品", "浏览者可以按关键词和状态查询允许公开的失物信息。", "浏览者",
                         before=("仅查询当前用户可见的记录。",), steps=("输入关键词或选择状态。", "显示结果并提供分页。"),
                         failures=("没有匹配时显示空状态。",), checks=("关键词和状态筛选生效。", "已关闭记录不出现在默认结果。"),
                         fields=(_field("query", "搜索词", required=False), _field("status", "物品状态", required=False), _field("page", "页码", "integer", required=False))),
            _requirement("认领申请和审核", "认领者可提交申请，授权的发布者可查看和处理。", "认领者、发布者",
                         before=("目标物品开放认领。",), steps=("选择物品并填写认领说明。", "发布者审核并记录状态。", "申请者查看处理结果。"),
                         failures=("禁止认领本人发布的物品。", "已关闭物品无法再申请。"),
                         checks=("本人认领会被拒绝。", "审核结果和状态变化可追溯。"),
                         fields=(_field("item_id", "物品编号"), _field("reason", "认领说明"))),
            _requirement("保护联系方式", "平台按权限提供失物信息与联系方式。", "浏览者、发布者",
                         before=("目标记录必须在调用者可见的范围内。",), steps=("读取可公开资料。", "由系统按权限决定是否包含联系方式。"),
                         failures=("未经授权的请求不返回私密字段。",), checks=("公开请求不含私密联系方式。", "越权写入会被拒绝。"),
                         fields=(_field("item_id", "物品编号"),)),
            _requirement("完成认领和关闭", "认领完成时关闭物品状态并通知相关用户。", "负责确认交接的发布者",
                         before=("认领申请已经获准。",), steps=("确认交接已完成。", "关闭认领入口并发送状态通知。"),
                         failures=("未获准申请无法关闭物品。", "通知失败保留状态并可补发。"),
                         checks=("发布者和认领者能看到完成状态。", "已关闭物品不再出现在默认待认领列表。"),
                         fields=(_field("claim_id", "认领编号"),), priority="Should"),
        ]
    elif domain == "booking":
        rows = [
            _requirement("维护可预约资源", "管理员可以维护资源及其可用状态。", "资源管理员",
                         before=("管理员有资源维护权限。",), steps=("输入资源编号和名称。", "设置可用状态并保存。"),
                         failures=("资源编号重复时拒绝保存。",), checks=("资源编号唯一。", "已停用资源不再接受预约。"),
                         fields=(_field("resource_code", "资源编号"), _field("name", "资源名称"), _field("available", "是否可用", "boolean"))),
            _requirement("查找时段并预约", "用户可以查询空闲时段并提交预约。", "预约用户",
                         before=("资源可用，用户有预约权限。",), steps=("选择资源和时段。", "提交后重新检查时段冲突。", "显示预约状态。"),
                         failures=("开始时间晚于结束时间或时段已被占用时拒绝申请。",),
                         checks=("重叠时段不会重复预约。", "成功提交后可查询自己的预约状态。"),
                         fields=(_field("resource_id", "资源编号"), _field("starts_at", "开始时间"), _field("ends_at", "结束时间"))),
            _requirement("审核预约申请", "管理员可以批准或拒绝待审预约。", "审批管理员",
                         before=("申请处于待审状态。",), steps=("查看申请。", "选择批准或拒绝并记录理由。", "展示结果给申请人。"),
                         failures=("无审批权限或状态已变化时拒绝重复修改。",),
                         checks=("审批结果保留操作人和时间。", "被拒申请能看到原因。"),
                         fields=(_field("reservation_id", "预约编号"), _field("decision", "审核决定"), _field("reason", "审核原因", required=False))),
        ]
    elif domain == "shopping":
        rows = [
            _requirement("浏览商品", "用户可以查找商品并查看价格和当前库存状态。", "购物用户",
                         before=("商品允许展示。",), steps=("打开列表并按关键词搜索。", "选择结果查看详细信息。"),
                         failures=("没有匹配时显示空结果。", "已下架商品不能加入购物车。"),
                         checks=("搜索只返回可展示商品。", "详情显示的价格与商品当前信息一致。"),
                         fields=(_field("query", "搜索词", required=False), _field("page", "页码", "integer", required=False))),
            _requirement("维护购物车", "用户能添加商品、修改数量和移除条目。", "购物用户",
                         before=("用户已登录，商品可售。",), steps=("选择商品与数量。", "购物车按已选数量重新计算金额。", "确认或移除条目。"),
                         failures=("数量小于一或超出库存时指出原因。",), checks=("数量和金额同步更新。", "库存不足时购物车不会超量。"),
                         fields=(_field("product_id", "商品编号"), _field("quantity", "数量", "integer"))),
            _requirement("提交和查询订单", "用户可以按购物车确认订单，并查询自己的状态。", "已登录购物用户",
                         before=("用户购物车非空。",), steps=("确认所选商品。", "系统重新检查价格和库存。", "生成订单并返回编号。"),
                         failures=("价格或库存变化时显示更新，等待用户重新确认。", "用户不能读取其他人的订单。"),
                         checks=("订单保存后能由本人按编号查询。", "确认前的库存异常不生成订单。"),
                         fields=(_field("cart_id", "购物车编号"),), returns=(_field("order_id", "订单编号"), _field("status", "订单状态"))),
        ]
        scope["open_questions"] = ["首期是否需要真实支付、物流或售后退款，以及各自的验收范围需确认。"]
    elif user_checks:
        rows = []
        scope["open_questions"] = ["待确认与具体操作相关的参与者和业务数据。"]
    else:
        rows = [
            _requirement("完成核心业务操作", f"用户可以进入「{idea}」的核心流程并获得结果。", "目标用户（待确认）",
                         before=("已确定首期入口与启动条件。",), steps=("进入首期核心流程。", "提交必要信息并查看操作结果。"),
                         failures=("缺少输入或服务失败时显示原因，用户可以返回修改。",),
                         checks=("满足前置条件能从入口到达可辨认的结果状态。", "输入缺失时不产生错误的成功记录。")),
            _requirement("保存和查询业务数据", "用户或授权角色能查询已有业务记录。", "授权用户",
                         before=("存在当前用户可访问的业务记录。",), steps=("按已确定的条件查询。", "查看匹配结果或空状态。"),
                         failures=("提交无效数据时拒绝写入。", "查询其他用户的私密记录时拒绝访问。"),
                         checks=("允许保存的数据可按约定查询。", "失败写入不留下不完整记录。")),
            _requirement("权限检查与失败提示", "系统能在关键操作中告知用户权限或处理失败。", "使用关键操作的用户",
                         before=("已确定角色及关键操作的权限。",), steps=("判断身份和操作权限。", "允许后执行操作并报告结果。"),
                         failures=("无权限时拒绝执行且不泄露私密数据。",),
                         checks=("未经授权的操作不会产生状态变更。", "失败信息能区分权限问题与输入问题。")),
        ]
        scope["open_questions"] = ["核心业务的具体参与者、业务字段、权限矩阵与完成标准需确认。"]
        scope["needs_detail"] = True

    if user_checks:
        extra = [check for check in user_checks if not any(check in row["acceptance"] for row in rows)]
        if extra:
            rows.append(_requirement(
                "用户指定的业务行为", "。".join(extra) + "。", "使用者",
                before=(),
                steps=[check for check in extra if not _EXCEPTION.search(check)],
                failures=[check for check in extra if _EXCEPTION.search(check)],
                checks=extra,
            ))

    for index, row in enumerate(rows, 1):
        row["req_id"] = f"REQ-{index:02d}"
    scope["target_users"] = list(dict.fromkeys(str(row["actor"]) for row in rows))
    return rows, scope
