"""出表前的文字润色。

只做「怎么说话」层面的整理，不碰任何事实——时间、地点、日期、参会人名单
一律以云文档为准。规则全部可在 config.json 的 polish 段里开关和扩充。

三类规则：
  1. 称谓补全   王行 → 王行长
  2. 部门去人名 机构客户部孙军总经理 → 机构客户部负责人（总行的人不动）
  3. 动词前缀   召开条线周例会 → 条线周例会
"""

from __future__ import annotations

import re

# 称谓补全：「王行」→「王行长」。
# 只在「X行」后面紧接分隔符或结尾时才补——「全体行领导」「支行行长」里的
# 「行」后面跟的是别的字，绝不能动。
#
# 两道闸，缺一不可：
#   ① X 必须在常见姓氏表里。否则「刘展总一行」「分两行写」这类会被补成
#      「一行长」——2026-11-09 真实踩到过，老爸的稿子里也带着这个错字。
#   ② X 不在 BAD_BEFORE 里。「全行」「各分行」「自行业务」这些词的头字
#      恰好也在百家姓里（全、各），必须靠黑名单拦下来。
RE_ABBR_HANG = re.compile(r"([\u4e00-\u9fa5])行(?=[、，,；;／/\s]|$)")
BAD_BEFORE = set("银分支总同发运营各建交农工中招兴民华夏平光广深"
                 "一二三四五六七八九零十两几多数半每本此该另自暂")

# 常见姓氏（百家姓去掉与机构词冲突的字）。只用于「X行」补全，宁可漏补不错补；
# 真来了生僻姓氏的领导，往这里加一个字即可。
SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻"
    "柏窦章云苏潘葛范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费廉岑薛雷贺倪汤殷罗"
    "毕郝安常乐傅卞齐康伍余顾孟黄穆萧尹姚邵汪祁毛狄米贝明计伏成戴谈宋茅庞熊"
    "纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊"
    "胡凌霍万卢莫房裘解应宗丁宣邓郁单杭洪包左石崔吉龚程邢裴陆荣翁惠封靳段富"
    "焦巴侯车班秋仲伊宫宁仇甘厉祖武符刘景詹龙叶黎白怀蒲从鄂索赖卓蔺屠蒙池乔"
    "翟谭劳姬申扶冉雍桑桂牛通边燕冀浦尚温庄晏柴瞿阎慕连茹艾容向古易慎戈廖庾"
    "居衡步都耿满弘匡国文寇广东欧沃利蔚越隆师巩聂晁融冷辛那简饶曾沙丰巢关查"
    "荆红游权盖益桓"
)

# 部门去人名，两种写法分开处理，避免把「部室总经理室」这种机构名拆坏。
#   ① 部门 + 姓名(2~3字) + 职务
RE_DEPT_NAME_TITLE = re.compile(
    r"([\u4e00-\u9fa5]{2,12}(?:部|中心|室|科|处|支行))"
    r"([\u4e00-\u9fa5]{2,3})"
    r"(副总经理|总经理|副主任|主任|经理|部长|处长|科长)(?!室)"
)
#   ② 部门 + 姓(1字) + 总，如「分行零贷部王总」
RE_DEPT_SURNAME_ZONG = re.compile(
    r"([\u4e00-\u9fa5]{2,12}(?:部|中心|室|科|处|支行))"
    r"([\u4e00-\u9fa5])总(?![经理室])"
)

# 动词前缀：只在开头去掉。「参加」和「陪」都不动——
# 不少会议正式名称就以「参加」起头；「陪华泰拜访…」去掉「陪」会变成
# 「华泰拜访…」，反而不通顺，这类留给老爸手动改。
RE_PREFIX = re.compile(r"^(?:召开|组织召开|举办|组织开展)")

# 材料准备里的占位斜杠
SLASH_ONLY = ("/", "／", "／ ", "-", "——")


def _cfg(cfg: dict) -> dict:
    return (cfg or {}).get("polish") or {}


def fix_abbr(text: str, cfg: dict | None = None) -> str:
    """简称补全：王行 → 王行长。"""
    if not text or not _cfg(cfg or {}).get("abbr", True):
        return text

    def _one(m: re.Match) -> str:
        ch = m.group(1)
        # 黑名单优先：全行、自行、一行、各分行
        if ch in BAD_BEFORE or ch not in SURNAMES:
            return m.group(0)
        return ch + "行长"

    return RE_ABBR_HANG.sub(_one, str(text))


def fix_dept_person(text: str, cfg: dict | None = None) -> str:
    """部门后面跟人名和职务的，去掉人名，换成「负责人」。

    「机构客户部孙军总经理」→「机构客户部负责人」
    「总行普惠部崔亮总」不动——总行来的人要留名字。
    """
    pcfg = _cfg(cfg or {})
    if not text:
        return text
    keep_owner = tuple(pcfg.get("keep_owner_prefix") or ("总行", "省行"))

    def _skip(dept: str) -> bool:
        return any(k and dept.startswith(k) for k in keep_owner)

    def _one(m: re.Match) -> str:
        dept = m.group(1)
        return m.group(0) if _skip(dept) else dept + "负责人"

    out = RE_DEPT_NAME_TITLE.sub(_one, str(text))
    return RE_DEPT_SURNAME_ZONG.sub(_one, out)


def drop_prefix(text: str, cfg: dict | None = None) -> str:
    """去掉开头的「召开」「陪」这类动词。"""
    if not text or not _cfg(cfg or {}).get("drop_prefix", True):
        return text
    out = RE_PREFIX.sub("", str(text)).strip()
    return out or str(text)


def fix_material(text: str, cfg: dict | None = None) -> str:
    """材料准备列只写了斜杠或横杠的，清成空白。"""
    if not _cfg(cfg or {}).get("clear_slash", True):
        return text
    if str(text or "").strip() in SLASH_ONLY:
        return ""
    return text


def polish_text(text: str, cfg: dict | None = None) -> str:
    """事项名：先去动词前缀，再补称谓。"""
    out = drop_prefix(text, cfg)
    out = fix_abbr(out, cfg)
    return out


def fix_leader_and(text: str, cfg: dict | None = None) -> str:
    """「范行长及风险板块相关人员」→「范行长 / 风险板块相关人员」。

    老爸的习惯是参会人员一人一行，领导后面不跟「及」连着往下写。
    只对 config.collision.leaders 里那几位领导生效——「三部门及投行部」
    这种部门并列不动，那种他改的是「和」或者「、」，不是换行。
    """
    pcfg = _cfg(cfg or {})
    if not text or not pcfg.get("split_leader_and", True):
        return text
    leaders = tuple(((cfg or {}).get("collision") or {}).get("leaders") or ())
    out = str(text)
    for name in leaders:
        if name and f"{name}及" in out:
            out = out.replace(f"{name}及", f"{name}\n")
    return out


def polish_people(text: str, cfg: dict | None = None) -> str:
    """参会人员：领导后面拆行 + 部门去人名 + 称谓补全。"""
    out = fix_leader_and(text, cfg)
    out = fix_dept_person(out, cfg)
    out = fix_abbr(out, cfg)
    return out


def apply_all(items: list, cfg: dict) -> list:
    """就地润色所有条目，并记下每条改了哪几处。返回被改过的条目列表。"""
    pcfg = _cfg(cfg)
    if not pcfg.get("enabled", True):
        return []
    touched = []
    for it in items:
        before = (it.text, it.people, it.material)
        it.text = polish_text(it.text, cfg)
        it.people = polish_people(it.people, cfg)
        it.material = fix_material(it.material, cfg)
        if (it.text, it.people, it.material) != before:
            touched.append(it)
    return touched


# ---------------------------------------------------------------- 未识别称呼

# 「吉总」「唐总」这种前面不带部门的光杆称呼，程序不猜，原样留着，
# 出表时列清单让老爸手动过一遍。
RE_BARE_TITLE = re.compile(
    r"(?<![\u4e00-\u9fa5])([\u4e00-\u9fa5]{1,3})(总经理|总|主任|经理|部长|处长)"
)
# 这些是正常叫法，不算「吃不准」
KNOWN_BARE = {
    "崔亮总", "刘展总", "行长", "董事长", "总书记", "总经理室",
}


def unknown_terms(items: list) -> list:
    """列出没能自动归一的称呼，供出表时提示。"""
    seen, out = set(), []
    for it in items:
        for m in RE_BARE_TITLE.finditer(it.people or ""):
            whole = m.group(0)
            if whole in KNOWN_BARE or whole in seen:
                continue
            # 「部负责人」「总经理室」这类已经是规范写法的跳过
            if "负责人" in whole or whole.endswith("室"):
                continue
            seen.add(whole)
            out.append((whole, it.filler or ""))
    return out
