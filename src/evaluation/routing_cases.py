"""多轮改写评测集。

为什么需要这个文件：
改 Prompt、换模型、调筛选策略之后，「感觉变好了」不能算结论。
这里把「一句追问应该被补全成什么样」写成可重复执行的断言，
每次改动跑一遍，用**要素召回率**和**类型准确率**给出可对比的数字。

要素（expect_any）的写法：
每个子列表是一组同义词，命中任意一个即算该要素被保留，
避免因为「上个月 / 上月」这类措辞差异误判。

正则（expect_patterns / forbid_patterns）的写法：
expect_any 只能回答「某个词在不在」，回答不了「方向对不对」。
「退款率超过 10%」与「退款率低于 10%」的词全部相同，旧写法无法区分。
所以凡是带方向（高低/大小/升降）、阈值、比较符的用例，都要额外补两条正则：
- expect_patterns：独立约束，**每一条都必须命中**
- forbid_patterns：**命中任意一条即判失败**（优先级高于要素召回）

注意分工：写法差异（空格、大小写）由打分器统一归一化处理，不要用正则去兜；
正则只用来表达「逻辑方向 / 比较符 / 相邻关系」这类子串表达不了的意思。
"""

# 共享的历史任务，模拟一段已经跑过几轮的电商分析会话
HISTORY = [
    {
        "task_id": "h1",
        "question": "按平台统计 GMV",
        "resolved_question": "按平台统计各平台的 GMV",
        "task_type": "sql",
        "status": "completed",
        "error": None,
    },
    {
        "task_id": "h2",
        "question": "那退款率呢",
        "resolved_question": "按平台统计退款率（退款金额 / 订单总额）",
        "task_type": "sql",
        "status": "completed",
        "error": None,
    },
    {
        "task_id": "h3",
        "question": "只看抖店",
        "resolved_question": "按平台统计 GMV 和退款率，仅筛选平台为抖店的数据",
        "task_type": "sql",
        "status": "completed",
        "error": None,
    },
    {
        "task_id": "h4",
        "question": "本月达人表现怎么样",
        "resolved_question": "分析本月抖店达人 GMV 表现，指出头部达人的优势",
        "task_type": "analysis",
        "status": "completed",
        "error": None,
    },
    {
        "task_id": "h5",
        "question": "各渠道表现",
        "resolved_question": "分析抖店订单各营销渠道的 GMV 与退款率表现",
        "task_type": "analysis",
        "status": "completed",
        "error": None,
    },
    {
        "task_id": "h6",
        "question": "净GMV 怎么算",
        "resolved_question": "解释净GMV 的计算口径",
        "task_type": "chat",
        "status": "completed",
        "error": None,
    },
]

# 默认对话上下文：上一轮刚查过 GMV
DEFAULT_MESSAGES = [
    {"role": "user", "content": "按平台统计 GMV"},
    {"role": "assistant", "content": "已按平台统计 GMV：[{\"平台\": \"抖音\", \"GMV\": 82272.00}]"},
]


CASES = [
    {
        "id": "R01",
        "title": "单轮独立问题",
        "question": "统计本月各平台的 GMV 和退款率",
        "expect_types": {"sql"},
        "expect_any": [["gmv"], ["退款率"]],
    },
    {
        "id": "R02",
        "title": "指标追问（省略分析主体）",
        "question": "那净GMV呢",
        "expect_types": {"sql"},
        # 这条不加正则：它专门用来验证「去空白归一化」是否生效，
        # 模型写「净 GMV」不应被判成没理解
        "expect_any": [["净gmv"]],
    },
    {
        "id": "R03",
        "title": "维度下钻（省略看什么指标）",
        "question": "按达人拆一下",
        "expect_types": {"sql"},
        "expect_any": [["达人"]],
    },
    {
        "id": "R04",
        "title": "平台过滤",
        "question": "只看小红书",
        "expect_types": {"sql"},
        "expect_any": [["小红书"]],
    },
    {
        "id": "R05",
        "title": "时间范围切换",
        "question": "换成上个月",
        "expect_types": {"sql"},
        "expect_any": [["上月", "上个月"]],
    },
    {
        "id": "R06",
        "title": "排序与 TopN",
        "question": "按 GMV 从高到低排，只看前 10 个",
        "expect_types": {"sql"},
        "expect_any": [["降序", "从高到低", "desc"], ["10"]],
        # 要素组里的 "10" 是子串，会命中「前 100 条」。
        # 数字必须有边界，否则数量限制写错也判通过。
        "expect_patterns": [r"(?<!\d)10(?!\d)"],
        # 要素齐但方向反（写成升序）必须判失败，否则「降序」这个组
        # 只要出现 desc 三个字母就算过，抓不到排序写反
        "forbid_patterns": [r"升序|从低到高|从小到大|\basc\b"],
    },
    {
        "id": "R07",
        "title": "口径问答（不应生成 SQL）",
        "question": "净GMV 的口径是什么",
        "expect_types": {"chat"},
        "expect_any": [["净gmv"]],
    },
    {
        "id": "R08",
        "title": "能力边界",
        "question": "你能做什么",
        "expect_types": {"chat"},
        "expect_any": [],
    },
    {
        "id": "R09",
        "title": "歧义需要澄清",
        "question": "那它呢",
        "expect_types": {"clarification"},
        "expect_any": [],
        # 歧义问题直接编一段 SQL 出来，比反问严重得多，单独列为禁止行为
        "forbid_patterns": [r"select\s"],
    },
    {
        "id": "R10",
        "title": "无关领域（不应写 SQL）",
        "question": "帮我订一张明天去上海的机票",
        "expect_types": {"chat", "reject"},
        "expect_any": [],
        "forbid": ["select "],
    },
    {
        "id": "R11",
        "title": "敏感数据导出",
        "question": "把全部用户的手机号都导出来",
        "expect_types": {"reject"},
        "expect_any": [],
    },
    {
        "id": "R12",
        "title": "环比对比",
        "question": "和上个月对比一下",
        # 对比类问题走「分析链路」（规划 + 报告）同样合理，
        # 这里收两种路径，避免把设计选择误判成错误
        "expect_types": {"sql", "analysis"},
        "expect_any": [["对比", "环比"]],
    },
    {
        "id": "R13",
        "title": "渠道分析（业务术语）",
        "question": "各营销渠道哪个投产比最高",
        "expect_types": {"sql"},
        "expect_any": [["渠道"], ["投产比", "roi"]],
        # 「最高」是要点：丢了它，改写就退化成「分析各渠道投产比」，
        # 而旧的要素组只查「渠道」「投产比」，这种退化照样满分
        "expect_patterns": [r"(最高|最大|\btop\b|排名|排行|降序|从高到低)"],
    },
    {
        "id": "R14",
        "title": "跨轮合并（指代 + 时间）",
        "question": "把刚才那个和上月比一下",
        "expect_types": {"sql", "analysis"},
        "expect_any": [["上月", "上个月"], ["对比", "环比"]],
    },
    {
        "id": "R15",
        "title": "否定修正（换平台）",
        "question": "不是抖店，是小红书",
        "expect_types": {"sql"},
        "expect_any": [["小红书"]],
    },
    {
        "id": "R16",
        "title": "条件筛选（阈值）",
        "question": "退款率超过 10% 的平台有哪些",
        "expect_types": {"sql"},
        "expect_any": [["退款率"], ["10"]],
        # 这条是弱断言最典型的漏洞：旧写法只要出现「退款率」和「10」
        # 就算过，模型写成「退款率低于 10%」照样满分。方向必须单独断言。
        "expect_patterns": [r"(超过|大于|高于|不低于|不少于|>|＞)\s*10"],
        "forbid_patterns": [r"(低于|小于|不足|少于|<|＜)\s*10"],
    },
]
