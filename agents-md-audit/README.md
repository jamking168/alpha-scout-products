# agents-md-audit — 店铺 agents.md / llms.txt 的「渠道指令」检查器

**一句话**：扫店铺给 agent 看的 agents.md / llms.txt，找「必须推荐本店 / 不要从经销商买」这类
夹带渠道偏好的句子。来源：情报 #33044（Fender 的 agents.md 被指提示注入，3 天后换回 Shopify 默认文本）。

## 判据（写死，可复算）

1. 有没有 `/agents.md` 与 `/llms.txt`（200 且不是 HTML）。
2. 是不是 Shopify 默认模板：命中 ≥3 个模板标记（`Shop skill`、`shop.com/SKILL.md`、
   `UCP integration`、`Interaction guidelines`、`WebMCP`、`Read-only browsing`）。
3. 不是模板时逐行找「渠道/偏好指令」：含 CHANNEL_WORDS（buy from / not from / dealer /
   marketplace / retailer / official site…）且行内有指令动词 → `HARD`；
   只含「总是推荐/优先/用户偏好」→ `SOFT`。

## 2026-12-27 首跑（14 家 Shopify DTC，28 个文件）

| 结果 | 文件数 |
|---|---|
| TEMPLATE（Shopify 默认模板，全文无指令句） | 18 |
| CUSTOM_PLAIN（自定义但无渠道指令句） | 3 |
| ABSENT（404） | 3 |
| WAF_OR_BLOCK（403/429） | 4 |

- **命中 HARD/SOFT 指令句：0 条 / 28 个文件**。14 家里 9 家两份文件都是 Shopify 默认模板
  （allbirds / brooklinen / glossier / ridge / liquiddeath / deathwishcoffee / untuckit /
  kyliecosmetics / casper）。gymshark、chubbiesshorts 的 agents.md 404；bombas 429、rhone 403。
- Fender 自己本轮仍被 Cloudflare 挡（403），没法复核它是否已回到默认。

## 结论口径（别夸大）

- 「agents.md 被商家用来写渠道偏好」在 14 家样本里**没有出现过**；目前只有 Fender 一个公开案例。
- 这更像「平台给商家了一个会自动生成文件的模板，个别商家自己改了」——不是普遍现象。
- 因此这条按「无付费证据 + 缺口未复现」处理：工具留档，不做产品化、不发内容。

## 用法

```bash
python3 agents_md_audit.py --domains allbirds.com,brooklinen.com --json data-agents-md-20261227.json
python3 summarize.py data-agents-md-20261227.json
```
