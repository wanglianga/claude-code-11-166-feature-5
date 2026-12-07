# 高校履修与毕业预审应用（候选认可协议 ＋ 先修/联修/学期登记模拟）

面向高校的履修管理与毕业预审演示系统。**全栈应用**：React + TypeScript + Vite 前端，FastAPI + SQLAlchemy + SQLite 后端，全部使用虚构院系、虚构课程与本地账号，**不接真实学籍系统或真实选课系统**。

本交付包含两条贯通的业务线：

- **线 A · 毕业预审候选认可（0-1 基线，保留并继续可用）**：学生/辅导员提交“具体课号 → 具体要求叶子”的归类候选 → 分要求审核员对明确课程集合给**有条件认可** → 教务处对整份分配一次校验、一次正式化。
- **线 B · 先修 / 联修 / 学期登记模拟（本次 feature-5 新增）**：学院定义先修（全部/任选、已通过课次证据、有范围例外）与联修闭合组；实际教学班有时段与有限座位；学生维护个人课篮并预查；平台按**不可分联修闭合组逐组正式登记**（提交前明确允许部分登记）；名额临保、正式登记、真实退选分账记录；支持例外审批/撤回与退补选级联；自带本地教务登记模拟端。

课程以**稳定课号**标识，同名不同课号是不同课程、互不等价；学分以整数半学分存储（1 学分 = 2 半学分）。

---

## 一、线 B：平台选择的正式提交协议（只实现这一种，全流程贯通）

题目给出两种正式提交边界，本平台**选择并只实现「按不可分联修闭合组逐组正式登记（分组部分成功）」**：

1. 课篮（`BasketItem`）保存的只是**拟修计划**，可随时预查时段冲突、先修资格、名额；加入课篮不占座、不增学分。
2. 学生提交前必须在页面勾选**知情确认**：系统列出课篮被划分成的全部闭合组与成员，学生明确**允许部分登记**；缺少同意或漏确认任何一组，接口返回 400。
3. 引擎把学院联修组用**并查集**合并为闭合组件：单个联修组（A⇄B）保留组号 `CORE_AB`；重叠组（`LOOP_AB={L301,L302}` 与 `LOOP_BC={L302,L303}`）合并为三课闭环 `CMP:L301+L302+L303`。**联修循环合法**，不是无解。
4. 每个闭合组在**单个数据库事务**内原子登记：组内所有教学班的 `Enrollment` 一同插入、临保一同转正式；任一步失败则整组不成，**两课端内状态必须一同成或一同不成**。组与组之间独立提交、各自落 `GroupSubmission`，因此合格组可先成、无关缺额组失败待补（部分成功）。
5. 提交结果与模拟端都**逐组显示正式已成 / 未成及具体原因**；不会把未成功的课程勾成绿色。
6. **幂等与未知回复处理**：提交带 `client_submit_id`（学生端用 UUID，后端也可自动生成），同一学生同一键重放返回原提交单（`replay=true`），不再占座；每个提交单有人类组号 `batch_no`（`SB000001`…），回复未知时用 `GET /api/registration/submit-batches/{batch_no}` 按组号查询。

另有「**整篮预演**」（`POST /api/registration/basket/whole-rehearsal`）真实执行另一种边界（整篮一次登记）的模拟：对所有名额可保的教学班创建 `SeatHold(whole_rehearsal, holding)`，若整篮未齐（例如无关独立课 C 无座，或先修不齐），则**已取得的临保（含联修 AB 的两条）全部置为 released 并写明原因，全篮不产生任何 Enrollment**。这是预查/对照工具，不是第二条正式协议。

> 平台不提供“只登记联修组中一门”或“只有整篮一个入口”的自由：联修成员只能整组加入、整组提交；任何 API 路径都无法拆分闭合组。

## 二、线 B：核心领域规则（两种箭头绝不混成一种）

### 1. 先修箭头（Prerequisite，有方向、跨学期、看证据）

- 学院为目标课程定义 `PrereqRule`：`mode=all`（所列先修**全部**有确认通过）或 `mode=any`（**任选一门**有确认通过），按学期生效。
- 判定只认真实成绩台账中**未失效的 `passed` 课次**（复用线 A 的 `effective_passed`：重修只取一次有效通过）；每条先修都给出证据：满足时列出成绩事实 id、学期、第几次修读、确认日；不满足时区分 `in_progress / unknown / failed / missing` 并给出中文说明。**仍在修或待核不能当通过。**
- **先修循环是规则错误**：`GET /api/registration/rules` 返回 `prereq_cycles`（种子含 `CY101↔CY102`），学院保存会形成循环的规则时接口 400 拒绝；登记引擎对可达循环返回“先修规则存在循环（规则错误）”，即使有例外也不绕过（循环属于学院规则本身错误）。
- **有范围的先修例外 `PrereqException`**：仅「本人 + 目标课程 + 本学期」有效，由学院管理员批准；只豁免先修门槛，**不增加已获学分**，也不绕过联修分组、时段冲突与名额。例外可撤回（`revoked`）；申请/批准/驳回/撤回与每次拒绝均保留留痕。撤回后**新登记**按当前依据重新校验；撤回前已正式在册的记录不溯及（与线 A“旧单保留依据”的纪律一致）。

### 2. 联修箭头（Co-requisite，同学期、整组原子、循环合法）

- 学院定义 `CoReqGroup`（组号、标题、成员课号、学期）；引擎对全部活跃组做并查集闭包，得到不可拆闭合组件。
- 课篮中只选了组内一门时，预查明确报“闭合组不可拆分：还缺成员 X、Y”；提交该组直接失败且不产生任何在册。
- A 要求同修 B、B 要求同修 A 就是一个二元闭合组；跨三课的闭环由重叠组自然合并。系统从不把联修循环判为死锁。

### 3. 教学班、时段与名额

- `ClassSection` 是课程在某学期的**实际教学班**：`section_no`、教师、`day_of_week`（1=周一…7=周日）、`start_period/end_period`（含端点节次）、教室、`capacity`。
- 时段冲突：同日且节次区间相交即冲突（如 `A101-01` 周一第 1-2 节 与 `C103-02` 周一第 1-2 节）。预查同时检查课篮内两两冲突、以及与该生**已正式在册**教学班的冲突。
- 余座 `remaining = capacity − 有效 Enrollment 数 − holding 状态 SeatHold 数`；名额条在页面以进度条与“余 N/容量”展示。

### 4. 抢座并发与原子成组

- 分组登记的“重读名额 → 建临保 → 建在册 → 临保转正式”临界区由进程内全局锁串行化，SQLite 连接设置 `busy_timeout=10000` 与 `timeout=30`；锁外先结束读事务、锁内 `rollback()` 后重读，保证并发胜者的已提交座位可见。
- 同一个闭合组的两课登记在**同一事务**提交：要么两条 `Enrollment` 都成立，要么都不成立。确定性验证包括：真实线程 + 独立会话 + Barrier 的双窗口抢座测试（`test_07`），以及真实 HTTP 双线程冒烟（`smoke_registration.py` 第 8 步）。

### 5. 退选完整性（不能先删 B 留下无资格 A）

对一条在册记录调用 `POST /api/registration/enrollments/{id}/withdraw`，支持三种合法出路：

1. **整组同退（默认 cascade）**：若该 `group_key` 还有其他在册成员且无学院解除，组内全部 `Enrollment` 置 `withdrawn`，分别写 `WithdrawalRecord`（发起者 `student_withdraw`，连带成员 `cascade_withdraw`）。
2. **补合法联修（replace）**：指定**同一课程**的另一个合法教学班（资格/时段/名额重新校验），旧班写 `replacement` 退选记录、新班原子在册，闭合组其余成员保留；用别的课程顶替会被 400 拒绝。
3. **学院确认解除（GroupRelease）**：学院对「学生 + 学期 + 闭合组号」出具 `GroupRelease` 后，组内成员可单退，退选记录 kind 为 `college_release`；解除本身可撤回。

### 6. 三套账始终分开（题目硬要求）

| 账本 | 表 | 含义 | 是否增学分 |
| --- | --- | --- | --- |
| 真实已得分 | `GradeFact`（线 A） | 已确认通过/未通过/在修/未知成绩事实 | 只有有效通过计入 |
| 课篮计划 | `BasketItem` | 学生保存的拟修教学班 | 否 |
| 正式在册 | `Enrollment` | 本学期教学班正式登记（模拟端） | 否（2026-2 新课无通过成绩） |
| 名额临保 | `SeatHold` | 提交内临保（converted）/ 整篮预演临保（released） | — |
| 真实退选 | `WithdrawalRecord` | 本人退/连带退/换班/学院解除四类记录 | — |

后来 `X104` 实际通过（学院在模拟端“成绩确认”或线 A 成绩更正）只会更新先修证据、解除待核；**不会自动给任何别的教学班抢座或登记**，学生必须重新显式提交。线 A 的“毕业预审计划/正式用途”与线 B 的“课篮/在册/得分”同样互不串账。

---

## 三、本题种子剧本（学期 `2026-2`，与题目样例一一对应）

新账号密码均为 `123456`，全部为虚构本地账号。

| 账号 | 角色 | 在剧本中的作用 |
| --- | --- | --- |
| `heyao` 何瑶 | 学生（id=9） | 主剧本：课篮预置 `A101-01/B102-01/C103-01`；`X104` 在修、`MATH101` 已于 2024-1 通过 |
| `chenmo` 陈默 | 学生（id=10） | 预置正式在册 `A101-01/B102-01`（CORE_AB）与 `C103-01`，使 A/B 各余 1 座、C 无座 |
| `gaofei` 高飞 / `sulin` 苏琳 | 学生（id=11/12） | 两个抢座窗口，课篮各预置 `R101-01+R102-01`（各容量 1） |
| `tuiyu` 屠宇 | 学生（id=13） | 退补选：级联退、`W102-01→W102-02` 换班补位、学院解除后单退 |
| `luyao` 陆遥 | 学生（id=14） | 三课闭环 `L301/L302/L303` 整组登记与不可拆分验证 |
| `anqing` 安庆 | 学生（id=15） | `ATOM_AB` 第二课 `AT102-01` 容量 0，验证整组原子不成 |
| `chenadmin` 陈老师 | 学院管理员（id=4） | 维护规则/教学班、批准与撤回例外、出具联修解除、确认 X 通过、查看模拟端 |
| `zhengjw` 郑老师 | 教务处（id=7） | 可查登记模拟端总览/花名册与台账 |
| `sudao` 苏辅导员 | 辅导员（id=3） | 可代学生操作课篮/提交/退选（页面带学生选择器） |

关键课程与规则：

- `A101 协同系统设计（联修A，3学分）`：先修 `all[X104]`；`A101-01` 周一 1-2 节、容量 2（陈默占 1，余 1）。
- `B102 并行算法设计（联修B，3学分）`：无先修；`B102-01` 周三 3-4 节、容量 2（陈默占 1，余 1）；`B102-02` 周四 7-8 节、容量 3（换班补位用）。`CORE_AB={A101,B102}` 互为同学期联修。
- `C103 编译原理（独立C，3学分）`：`C103-01` 周五 5-6 节、容量 1（陈默在册，**余 0 无座**）；`C103-02` 周一 1-2 节、容量 3（与 A101-01 同时段，用于重叠验证）。三课 A/B/C 主样例时段互不冲突、先修在“例外/通过”路径下齐备。
- `X104 程序设计基础（先修X，3学分）`：何瑶 2026-1 学期 `in_progress`（在修），后可由学院确认通过。
- 跨学期先修：`MATH101 高等数学`（何瑶 2024-1 已通过，4 学分）→ `MATH201 线性代数进阶` 规则 `all[MATH101]`。
- 任选关系：`MATH202 概率统计` 规则 `any[MATH101,X104]`（X 在修时仍可凭 MATH101 满足）。
- **同名不同课**：`DB301` 与 `DB302` 都叫「数据库系统」，分属智能科学学院与人文通识学院；`DB301 all[MATH101]`（何瑶满足）、`DB302 all[X104]`（X 在修时不满足），名字近似绝不互通。
- 三课闭环：`LOOP_AB={L301,L302}`、`LOOP_BC={L302,L303}`，闭包为 `CMP:L301+L302+L303`，三个教学班时段互不冲突、容量 20。
- 抢座组 `RACE_AB={R101,R102}`，`R101-01/R102-01` 容量均为 1；原子失败组 `ATOM_AB={AT101,AT102}`，其中 `AT102-01` 容量 0。
- 先修循环错误样例：`CY101 all[CY102]`、`CY102 all[CY101]`（无教学班，仅用于规则校验）。

**主剧本预期结果（与自动化冒烟一致）**：

1. 初始预查：`CORE_AB` 因 A 的先修 X104 在修而不合格（B 自身无先修，纯粹因联修闭包不能孤立入册）；`IND:C103` 名额 0；三时段不冲突。整篮预演 `whole_ready=false`，AB 两条临保创建后释放。
2. 不带例外首次提交：`CORE_AB` 与 `IND:C103` 均 `failed`，旧拒绝作为 `GroupSubmission`/批次保留；按组号可查、同键重放不占座；未勾选部分登记被 400 拦截。
3. `chenadmin` 批准何瑶的 A101 本学期例外后重试：**`CORE_AB` 原子成功，A/B 两课同时正式在册，共 6 学分（拟修/在册口径）；`IND:C103` 仍因无座失败、标“待补”**；A/B 余座变 0；何瑶真实已得分仍为 4 学分（仅 MATH101），课篮仍为 9 学分计划。页面不把三门全勾绿。
4. 撤回例外 → 何瑶退 B102 → 无解除，AB 整组连带同退 → 再次提交 AB 被 X 在修拦截（旧批准/旧成功记录仍在）。
5. 学院确认 X104 通过 → A 先修证据满足，但无任何自动登记 → 何瑶显式第四次提交，AB 凭真实通过证据再次成组，C 仍待补。
6. 支线：`tuiyu` 的 WD 组登记后用 `W102-02` 合法换班补位（W101 保留），学院出具 `WD_AB` 解除后 W101 单退。
7. 竞速：`gaofei` 与 `sulin` 在两个并发窗口提交 `RACE_AB`，模拟端只允许**一个合法组**成功（R101/R102 各一条在册且属于同一学生），另一组两课均无在册；组号查询与幂等重放不再占座。

---

## 四、页面与路由

| 路由 | 页面 | 可用岗位 |
| --- | --- | --- |
| `/login` | 登录页（含全部演示账号说明） | 公开 |
| `/student` | 学生课单与归类候选（线 A：成绩事实、要求树缺口、候选/认可/整审、异议） | student、counselor |
| `/basket` | **线 B 个人课篮**：五个选项卡——个人课篮与正式提交（预查/整篮预演/知情确认/分组提交/组号查询/目录加课）、先修证据、联修组解释、名额与正式登记（座位条/在册/临保/批次）、例外与退补选（申请/例外单/解除/退选办理/退选台账） | student、counselor（辅导员可切换学生） |
| `/program` | 培养方案与事实维护（线 A） | college_admin |
| `/registry` | **线 B 教务登记模拟端**：模拟端总览与教学班花名册、先修/联修规则与教学班维护、例外审批/联修解除/在修课次确认通过、登记/临保/退选台账 | college_admin、registrar |
| `/review` | 分要求审查与课程承诺（线 A） | requirement_reviewer |
| `/registrar` | 正式整审与异议更正（线 A） | registrar |
| `/audit` | 办理记录时间线 | 全部岗位（学生仅本人） |

后端同时提供 OpenAPI 3.x 文档与 Swagger UI：`http://localhost:8000/docs`（本项目为全栈，按任务约定前端页面已覆盖业务操作，Swagger 作为接口文档保留）。

## 五、目录结构

```
.
├── backend/                FastAPI + SQLAlchemy + SQLite
│   ├── app/
│   │   ├── main.py         入口（建表+种子，注册全部路由）
│   │   ├── models.py       ORM：线A模型 + 线B全部登记模型
│   │   ├── schemas.py      Pydantic 请求/响应模型
│   │   ├── auth.py         本地令牌与岗位依赖
│   │   ├── seed.py         幂等种子（线A场景 + 线B A/B/C/X/闭环/竞速/退补选数据）
│   │   ├── workflow.py     线A候选/认可/整审/更正工作流
│   │   ├── services/
│   │   │   ├── rules.py        线A规则引擎（有效通过、要求树、组合校验）
│   │   │   └── registration.py 线B引擎：闭合组并查集、先修证据/循环、
│   │   │                       预查、原子分组提交、整篮预演、级联退课
│   │   └── routers/
│   │       ├── auth/catalog/common/students/review/registrar.py（线A）
│   │       └── registration.py 线B全部 API（30 个路由）
│   ├── tests/
│   │   ├── test_01..test_05_*.py   线A 23 个场景测试
│   │   ├── test_06_registration.py 线B 11 个叙事/边界测试
│   │   └── test_07_race_seats.py   真实线程抢座/幂等/原子测试
│   ├── scripts/
│   │   ├── smoke_e2e.py            线A真实 HTTP 冒烟
│   │   └── smoke_registration.py   线B真实 HTTP 九步冒烟（含并发抢座）
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/               React 18 + TS + Vite
│   ├── src/pages/
│   │   ├── StudentPage / ProgramPage / ReviewPage / RegistrarPage / AuditPage / LoginPage（线A）
│   │   ├── BasketPage.tsx          线B学生端五选项卡
│   │   └── RegistryConsolePage.tsx 线B模拟端四选项卡
│   ├── src/{App.tsx,api.ts,auth.tsx,types.ts,components.tsx,styles.css}
│   ├── Dockerfile + nginx.conf
├── docker-compose.yml      一键启动 backend(8000) + frontend(8080)
└── data/                   SQLite 数据文件（运行后生成，已 gitignore）
```

## 六、本地启动

### 方式 A：Docker Compose 一键启动（交付推荐）

```bash
docker compose up --build
# 前端：http://localhost:8080
# 后端 API 与 Swagger：http://localhost:8000 （/docs）
```

数据保存在命名卷 `audit-data` 的 `/data/app.db`；停止用 `docker compose down`，加 `-v` 同时清数据。首次启动自动建表并写入全部种子（含线 B 剧本）。

### 方式 B：容器内预装运行时的本地进程开发

后端（Python 3.12，固定入口 `/opt/python-3.12/bin/python3`）：

```bash
cd backend
/opt/python-3.12/bin/python3 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
APP_DB_PATH=../data/dev.db ../.venv/bin/uvicorn app.main:app --reload --port 8000
```

前端（Node 22，固定入口 `/opt/node-22/bin/node`、`/opt/node-22/bin/npm`）：

```bash
cd frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com
/opt/node-22/bin/npm run dev      # http://localhost:5173 ，/api 代理到 8000
```

生产构建：`cd frontend && /opt/node-22/bin/npm run build`（产物在 `dist/`，Docker/nginx 直接托管）。

## 七、验证方式与实际执行结果（本会话已实际运行）

以下命令均在本工作区实际执行通过（Python 虚拟环境位于仓库根 `.venv`，前端依赖已安装并完成生产构建）：

```bash
cd backend
../.venv/bin/python -m pytest tests -q
# 结果：35 个测试全部通过（线A 23 个 + 线B test_06 11 个 + test_07 1 个），退出码 0

# 线B真实 HTTP 端到端（全新库启动服务后）：
APP_DB_PATH=/tmp/smoke-reg.db ../.venv/bin/uvicorn app.main:app --port 8011 &
../.venv/bin/python scripts/smoke_registration.py http://127.0.0.1:8011
# 结果：打印 [1]..[9] 全部分步断言并输出 SMOKE REGISTRATION OK
#   覆盖规则图/同名异课/跨学期、整篮预演释放、首次失败与幂等、例外批准→AB成C待补、
#   撤回+级联退+再拦截、X通过不自动抢座、换班补位+学院解除、真实HTTP双线程抢座、模拟端花名册

# 线A既有冒烟在新种子下回归（另一全新库、端口 8012）：
../.venv/bin/python scripts/smoke_e2e.py http://127.0.0.1:8012
# 结果：SMOKE E2E OK

cd ../frontend
./node_modules/.bin/tsc -b --force     # 类型检查 0 错误
/opt/node-22/bin/npm run build          # 构建成功：dist/assets/index-*.js 261.95 kB（gzip 76.83 kB）
```

另外做过运行时链路检查：Vite dev（5173）代理到 8000 后端，经 `/api/auth/login` 登录 `heyao` 后访问 `/api/registration/meta`、`/api/registration/rules` 返回正确（6 个联修组、CY 循环）；两个新页面模块经 Vite 转换均返回 200。

题目点名验证项与自动化用例对应：

| 题目要求 | 自动化/冒烟位置 |
| --- | --- |
| 同名不同课 | `test_06::test_01`（DB301/DB302 同名“数据库系统”、规则分流）、smoke [1] |
| 跨学期先修 | `test_06::test_01`（MATH101 2024-1 通过满足 MATH201） |
| 联修跨三课闭环 | `test_06::test_08`（闭包键、缺成员拒绝拆分、加组恢复）、smoke [1] |
| 课堂时间重叠 | `test_06::test_09`（A101-01 vs C103-02 周一 1-2） |
| 例外撤回与登记同刻 | `test_06::test_04/05`（批准后 AB 成；撤回→级联退→同刻再校验被拦）、smoke [4][5] |
| A/B/C 样例（整篮释放 vs 分组 AB 成 C 待补、不三绿） | `test_06::test_02/03/04`、smoke [2][3][4] |
| X 在修不算通过；X 后来通过不自动抢座 | `test_06::test_01/06`、smoke [6] |
| 双窗口抢最后座只许一组成功、按组号查、不另占一次、原子成组 | `test_07_race_seats.py`（真实线程）、`test_06::test_10`（零座第二课原子失败）、smoke [8]（真实 HTTP 并发） |
| 退 B 必须同退 A / 补合法联修 / 学院解除 | `test_06::test_05/07`、smoke [5][7] |
| 先修循环=规则错误；联修循环合法闭合 | `test_06::test_01/11`、控制台规则页、smoke [1] |
| 预审计划 / 正式在册 / 真实已得分始终分开 | `test_06::test_04` 三账本数值断言、`/overview` 的 `ledger` |

> 环境说明：本验证容器内没有 `docker` CLI（`which docker` 无结果），因此未在该容器内实际执行 `docker compose up --build`；交付的 `Dockerfile`/`docker-compose.yml` 保持标准 Python/Node/nginx 结构，后端依赖按 `requirements.txt`、前端依赖按 `package.json` 已在本地用同一镜像版本族（Python 3.12、Node 22）完成安装、测试与生产构建。验收环境可直接执行方式 A 的 Compose 一键启动。

### 手工演示剧本（页面操作）

1. 登录 `heyao / 123456`，进入「课篮·先修联修·学期登记」：顶部三个数字分别是真实已得分 4、正式在册 0、课篮拟修 9（学分）。
2. 「个人课篮」页点**预查**：看到 `CORE_AB` 红卡（A 的 X104 在修）与 `IND:C103` 红卡（C103-01 余 0），无时段冲突；点**整篮预演**看到“AB 临保释放、全篮未正式”。
3. 不勾例外直接勾选知情确认并提交：两组均“未成”，展开可见 X104 在修与 C 无座原因；用返回组号可在下方查询。
4. 换账号 `chenadmin / 123456` →「教务登记模拟端」→「例外审批」：批准何瑶的 `A101` 例外（备注会写明范围与不增学分）；可在同页「成绩确认」先不动 X。
5. 回到 heyao 页重新预查→勾选提交：`CORE_AB` 绿卡“正式已成”（#登记 两条，组内两课同事务），`IND:C103` 仍红“名额不足”；「名额与正式登记」页可见 A/B 余座 0、在册两条、临保两条已转正式、提交单历史两张；成绩数字仍为 4。
6. chenadmin 在例外页**撤回**该例外；heyao 在「例外与退补选」页对 `B102-01` 点退选：默认提示将连带退 `A101-01`，确认整组同退；台账出现 `student_withdraw`+`cascade_withdraw` 两条；再次提交被 X 拦截。
7. chenadmin 在模拟端「成绩确认」选择何瑶，把 `X104` 在修事实点“确认通过”；heyao 再提交：AB 凭真实通过成功，C 仍待补（体现 X 通过不自动抢座）。
8. 登录 `gaofei` 与 `sulin`（可两个浏览器/无痕窗口）各自进入课篮页，课篮已预置 RACE_AB 两件；几乎同时勾选提交：只有一人拿到 `RACE_AB` 成功组（R101/R102 各一条在册），另一人收到名额竞争失败且两课均未登记；用组号查询可核对。
9. 登录 `tuiyu` 演示退补选：对 `W102-01` 退选时选择补位 `W102-02`；再由 chenadmin 登记 `WD_AB` 解除后，可单退 `W101-01`。
10. chenadmin 的「模拟端总览」可展开任意教学班花名册（如 `A101-01` 为 chenmo+heyao），并查看临保/在册/退选三类台账与全部提交单。

线 A 的既有手工剧本（林晓 X/Y/Z 候选认可、王勉同名异课/重修/更正、教务整审等）仍按原 README 流程在 `/student`、`/review`、`/registrar` 页面操作，`scripts/smoke_e2e.py` 回归通过。

## 八、线 B API 摘要（均需 `Authorization: Bearer <token>`，完整字段以 `/docs` 为准）

- 元数据：`GET /api/registration/meta`
- 规则与目录：`GET /api/registration/rules`（含 components 闭包、prereq_cycles）、`GET /api/registration/sections`
- 学生视图：`GET /api/registration/students/{id}/overview`（课篮+预查+在册+退选+例外+解除+批次+临保）、`GET .../prereq-evidence`、`GET .../basket`、`GET .../enrollments`、`GET .../withdrawals`、`GET .../exceptions`
- 课篮：`POST /api/registration/basket/items`、`DELETE /api/registration/basket/items/{item_id}`、`POST /api/registration/basket/add-group`、`POST /api/registration/basket/precheck`、`POST /api/registration/basket/whole-rehearsal`
- 正式提交与查询：`POST /api/registration/submit`（`client_submit_id` 幂等、`consent_partial`、`consent_group_keys`）、`GET /api/registration/submit-batches?student_id=`、`GET /api/registration/submit-batches/{batch_no}`
- 退选：`POST /api/registration/enrollments/{id}/withdraw`（`resolution=cascade|replace`、`new_section_id`）
- 例外：`POST /api/registration/exceptions`、`GET /api/registration/exceptions`、`POST /api/registration/exceptions/{id}/decide`、`POST /api/registration/exceptions/{id}/revoke`
- 联修解除：`POST /api/registration/group-releases`、`GET /api/registration/group-releases`、`POST /api/registration/group-releases/{id}/revoke`
- 学院维护：`POST /api/registration/prereq-rules`（循环拒绝）、`POST /api/registration/coreq-groups`、`POST /api/registration/sections`
- 模拟端：`GET /api/registration/sim/overview`（college_admin/registrar）、`GET /api/registration/sections/{id}/roster`
