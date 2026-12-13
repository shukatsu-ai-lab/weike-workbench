# -*- coding: utf-8 -*-
"""WP3 样片墙：12 条原创示例稿，覆盖 12 个行业，供「同款文案一键带入制作页」。

全部原创，不抄外部文案。每条：{id, title, industry, style_id, topic,
scenes:[{text, layout}], caption, hashtags, cover_title}。
scenes 正文总字数控制在 60~200 字（验收口径）。
"""

SAMPLES = [
    {"id": "canyin-tandian", "title": "巷子口那家牛肉面", "industry": "餐饮探店",
     "style_id": "photo-slides", "topic": "探店推广一家社区牛肉面馆",
     "scenes": [
         {"text": "巷子口这家牛肉面，开了十二年，老板凌晨四点起来熬汤。", "layout": "hero"},
         {"text": "牛骨原汤配手工拉面，一碗下去从胃暖到心，人均才十八块。", "layout": "slides"},
         {"text": "就在文化路和建设街交叉口，早上七点到晚上九点，去晚可就卖完了。", "layout": "card"},
     ],
     "caption": "十二年的老汤，一碗暖到心。📍文化路建设街口\n#探店 #牛肉面 #宝藏小店",
     "hashtags": "#探店 #牛肉面 #宝藏小店 #人均十八", "cover_title": "十二年老汤"},

    {"id": "zhishi-sikou", "title": "私域不是拉群", "industry": "知识口播",
     "style_id": "lecture-ppt", "topic": "讲清私域运营的核心不是拉群而是留存",
     "scenes": [
         {"text": "很多人把私域理解成拉群发广告，这是最大的误区。", "layout": "hero"},
         {"text": "真正的私域是把你最值钱的客户沉淀下来，反复服务好。", "layout": "deck"},
         {"text": "记住三步：引流到个人号，打标签分层，再靠内容持续激活。", "layout": "flow"},
     ],
     "caption": "私域的核心从来不是拉群，而是留存和复购。\n#私域运营 #干货 #自媒体",
     "hashtags": "#私域运营 #用户增长 #干货分享", "cover_title": "私域不是拉群"},

    {"id": "daihuo-zhongcao", "title": "这瓶精华我回购五次", "industry": "带货种草",
     "style_id": "compare-card", "topic": "种草一款高性价比抗初老精华",
     "scenes": [
         {"text": "抗初老精华别乱买，贵的不一定适合你。", "layout": "comparison"},
         {"text": "这瓶我回购五次，三十八块用到视黄醇，早晚各一次，两周就能看到变化。", "layout": "card"},
         {"text": "链接我放下面了，想试的姐妹冲。", "layout": "hero"},
     ],
     "caption": "回购五次的平价抗初老精华，两周见变化。\n#好物推荐 #护肤 #抗初老",
     "hashtags": "#好物推荐 #护肤 #抗初老 #平价", "cover_title": "回购五次"},

    {"id": "mendian-richang", "title": "理发店的一天", "industry": "门店日常",
     "style_id": "image-card", "topic": "记录社区理发店真实经营日常",
     "scenes": [
         {"text": "早上九点开门，第一位是老顾客，十年就认我这把推子。", "layout": "card"},
         {"text": "一天三十多个头，忙起来水都顾不上喝一口。", "layout": "hero"},
         {"text": "晚上八点关门，扫扫地，明天接着来。", "layout": "hero"},
     ],
     "caption": "一把推子，十年老顾客，这就是我的日常。\n#门店日常 #理发店 #手艺人",
     "hashtags": "#门店日常 #手艺人 #社区小店", "cover_title": "十年一把推子"},

    {"id": "cuxiao-bobo", "title": "周年庆全场五折", "industry": "促销播报",
     "style_id": "stat-big", "topic": "门店周年庆全场五折大促播报",
     "scenes": [
         {"text": "三周年庆，全场五折，仅此三天，错过再等一年。", "layout": "stat"},
         {"text": "满两百再减五十，进店就送定制帆布袋一个，数量有限。", "layout": "stat"},
         {"text": "地址在万达广场一楼中庭，手慢无，赶紧安排上。", "layout": "hero"},
     ],
     "caption": "三周年庆🔥全场五折，仅3天，进店送帆布袋。\n#周年庆 #五折 #限时促销",
     "hashtags": "#周年庆 #五折 #限时 #薅羊毛", "cover_title": "全场五折"},

    {"id": "pinpai-xuanyan", "title": "我们只做一件事", "industry": "品牌宣言",
     "style_id": "aurora-film", "topic": "品牌理念宣言：十年专注一件事",
     "scenes": [
         {"text": "十年，我们只做一件事，把一双鞋做到极致。", "layout": "hero"},
         {"text": "从选料到成品，一百三十七道工序，一道都不将就，一双鞋要过三十双手。", "layout": "hero"},
         {"text": "慢一点，才能走得更远，这就是我们的答案。", "layout": "hero"},
     ],
     "caption": "十年，一百三十七道工序，只为一双好鞋。\n#品牌故事 #匠心 #国货",
     "hashtags": "#品牌故事 #匠心 #国货之光", "cover_title": "十年一件事"},

    {"id": "jiaopei-kecheng", "title": "三招搞定三角函数", "industry": "教培",
     "style_id": "chalk-doodle", "topic": "用三招快速记住三角函数公式",
     "scenes": [
         {"text": "三角函数公式记不住？教你三招，五分钟全记住。", "layout": "deck"},
         {"text": "第一招，画单位圆，正弦是纵坐标，余弦是横坐标。", "layout": "flow"},
         {"text": "第二招，口诀记符号，第三招，真题练手感，公式自然就熟了。", "layout": "flow"},
     ],
     "caption": "三角函数三招记牢，五分钟搞定公式。\n#数学 #学习方法 #教培",
     "hashtags": "#数学 #学习方法 #三角函数 #提分", "cover_title": "三招记牢"},

    {"id": "meiye-hufu", "title": "换季敏感肌急救", "industry": "美业",
     "style_id": "kids-illust", "topic": "换季敏感肌的护肤急救步骤",
     "scenes": [
         {"text": "换季脸就泛红刺痛？敏感肌急救记住三步。", "layout": "hero"},
         {"text": "停掉所有功效型产品，只用温和洁面加保湿霜。", "layout": "card"},
         {"text": "连续敷三天医用冷敷贴，情况严重一定去看医生。", "layout": "card"},
     ],
     "caption": "换季敏感肌三步急救，别再乱涂了。\n#护肤 #敏感肌 #美业",
     "hashtags": "#敏感肌 #护肤急救 #换季 #美业", "cover_title": "敏感肌急救"},

    {"id": "jianshen-zhifu", "title": "减脂别只看体重", "industry": "健身",
     "style_id": "motion-flow", "topic": "讲清减脂期体重不是唯一指标",
     "scenes": [
         {"text": "天天称体重，越称越焦虑？减脂别只盯着体重秤。", "layout": "hero"},
         {"text": "同样六十公斤，体脂率三十和二十，身材完全两回事。", "layout": "flow"},
         {"text": "真正该看的是围度、体脂率和镜子里的自己，一周量一次就够。", "layout": "flow"},
     ],
     "caption": "减脂别只看体重，围度和体脂率才是关键。\n#健身 #减脂 #科学健身",
     "hashtags": "#健身 #减脂 #体脂率 #自律", "cover_title": "别只看体重"},

    {"id": "chongwu-liangliang", "title": "猫咪换粮七天法", "industry": "宠物",
     "style_id": "comic-pro", "topic": "科普猫咪换粮要用七天过渡法",
     "scenes": [
         {"text": "给猫换粮直接换？小心它拉肚子给你看。", "layout": "hero"},
         {"text": "正确做法是七天过渡法，新旧粮按比例慢慢换。", "layout": "card"},
         {"text": "前三天新粮两成，中间两天五成，最后两天八成，肠胃才适应。", "layout": "flow"},
     ],
     "caption": "猫咪换粮七天过渡法，别再直接换了。\n#宠物 #养猫 #科学养宠",
     "hashtags": "#养猫 #换粮 #科学养宠 #铲屎官", "cover_title": "换粮七天法"},

    {"id": "qiche-baoyang", "title": "新车首保别错过", "industry": "汽车",
     "style_id": "neon-film", "topic": "提醒新车首保的时间和注意事项",
     "scenes": [
         {"text": "新车首保错过一次，等于给发动机埋雷。", "layout": "hero"},
         {"text": "首保一般在三千公里或三个月，以先到的为准，记得提前预约。", "layout": "card"},
         {"text": "保养时盯紧机油和滤芯，免费的别不好意思问。", "layout": "flow"},
     ],
     "caption": "新车首保别错过，三千公里或三个月先到为准。\n#汽车 #用车知识 #首保",
     "hashtags": "#汽车 #用车知识 #新车 #保养", "cover_title": "首保别错过"},

    {"id": "fangchan-kanfang", "title": "看房别只看样板间", "industry": "房产",
     "style_id": "dunes-film", "topic": "教刚需看房要避开样板间的坑",
     "scenes": [
         {"text": "看房只看样板间，交房一定失望。", "layout": "hero"},
         {"text": "样板间的家具都是定制的，比正常小一圈，显得空间特别大。", "layout": "comparison"},
         {"text": "记住看毛坯、看采光、看公摊，这三样才是真家底。", "layout": "flow"},
     ],
     "caption": "看房别被样板间迷惑，看毛坯看采光看公摊。\n#房产 #买房 #看房攻略",
     "hashtags": "#买房 #看房 #刚需 #避坑", "cover_title": "别只看样板间"},
]


def catalog(style_id=None):
    """全部示例稿（浅拷贝）；给 style_id 时只返回该风格的。"""
    out = []
    for s in SAMPLES:
        if style_id and s["style_id"] != style_id:
            continue
        d = dict(s)
        d["scenes"] = [dict(x) for x in s["scenes"]]
        out.append(d)
    return out


def get(sample_id):
    for s in SAMPLES:
        if s["id"] == sample_id:
            d = dict(s)
            d["scenes"] = [dict(x) for x in s["scenes"]]
            return d
    return None


def body_char_count(sample):
    """scenes 正文总字数（验收 60~200）。"""
    return sum(len(x.get("text", "")) for x in sample["scenes"])


if __name__ == "__main__":
    print("示例稿 %d 条" % len(SAMPLES))
    for s in SAMPLES:
        n = body_char_count(s)
        flag = "OK " if 60 <= n <= 200 else "!! "
        print("  %s%-18s %-8s 正文=%d字 风格=%s" % (flag, s["id"], s["industry"], n, s["style_id"]))
