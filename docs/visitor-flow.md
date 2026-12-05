# 导览和交接

## 名称的来源

标准矿物名称属于基本登记。俗名逐词登记出处、地域和展厅。局部俗名可覆盖更宽范围的俗名，标准标签始终有保留所有权。签发前先检查以下证据。

- 每个新增词被明确接受或拒绝。
- 同范围的相同归一拼写由一类矿物所有。
- 实体展签复核单记录的内容摘要等于当前候选版的摘要。
- 该草案源自现行版，且现行版没有被另一个签发替代。

发布后通过传承链回读签单。候选版仅两个馆内工位可见。旧签单照常存档，公开搜索使用现行签单。

## 如何解释一次访客查询

文本先做 Unicode NFKC、大小写和词元边界归一。中文允许连接词元，西文不跨单词内部找近似拼写。最长词条片段优先，退休词仍能识别为历史字样，但不指向矿物或更短词条。明确选了地域和厅时用适用范围。多种可能所有权时输出澄清范围及各自矿物代码。

识别后以当前展柜投影查实际标本。签名停展、闭厅、待过封和库存标本都不出在线方向。有多件时优先永久馆藏，再按厅柜号和标本号稳定排序。实际查询保存现行词典版、每个命中柜位的更新序列和柜位，预览只返回拟结果。使用旧单时历史仍可查，现场指引会复核词典、标本所在柜及展厅开放状态。

## 离线速查卡

巡展现场常断网，馆员从现行签单挑几张速查卡交给前台认矿。选卡只用原始查单的问句、地域和展厅；答复相同的问句共卡，歧义按签单给出的矿物代码和缺失范围作答，退役字样按签单标识为历史名。

卡数由馆员在签发时确定，按“覆盖的不同问句最多、覆盖的矿物种类次之、再次是问单数”取舍，可先用 `card-preview` 试看。缺卡、或问句要柜位时只能等联网：卡片只给矿物和歧义范围，不给柜号。

联网时撤下被换版改判的卡；`reconcile-cards` 可手动核对，在线工作进程也会自动核对。联网晚到的查单用 `record-card-use` 按当时所用的卡补记，同一 `request_id` 重试不重复计数。查卡接口 `reference-card` 返回可用的卡和舍掉问法的缘由。

```sh
python3 -m app call card-preview --role operator --body '{"limit":4}'
python3 -m app call issue-cards --role operator --body '{"limit":4}'
python3 -m app call reference-card --body '{"query":"lamp crystal"}'
python3 -m app call record-card-use --role operator --body '{"request_id":"OFF-17","query":"lamp crystal","hall":"NORTH-HALL"}'
python3 -m app call reconcile-cards --role operator --body '{}'
python3 -m app call list-cards --role operator --body '{"status":"withdrawn"}'
```

## 常用命令

```sh
python3 -m app call browse-cabinets --body '{"hall":"NORTH-HALL"}'
python3 -m app call search --body '{"request_id":"ASK-V01","query":"lamp crystal","expected_edition":"GLOSS-01"}'
python3 -m app call print-directions --role operator --body '{"request_id":"ASK-V01","accession":"JG-F01","slip_ref":"SIGN-V01"}'
python3 -m app call read-directions --body '{"request_id":"ASK-V01"}'
```
