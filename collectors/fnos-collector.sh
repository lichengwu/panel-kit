#!/bin/sh
# fnos-collector.sh — 飞牛 fnOS（Debian）上的面板采集器。**零依赖**：只读
# /proc、df、sensors、/proc/mdstat，不安装任何服务、不开任何端口。
#
# 为什么是"ssh 过来跑一条命令"而不是在设备上装 glances 之类的常驻服务：
#   常驻进程要有人守护、要开监听端口、系统更新后可能悄悄消失——而面板
#   只会安静地显示 DOWN。这条命令由面板机经路由器 ssh 触发，设备上不留
#   任何东西（除了本脚本本身，见下），重启不需要谁来拉起。
#
# 为什么需要本脚本（而不是把一长串命令塞进 ssh 参数）：
#   远端命令经 ssh 传递时，引号层级是真正的坑：不包引号会被本地 shell 解析，
#   双引号会让 $var 被本地提前展开成空（两者都在真机上踩过）。把逻辑放进
#   一个脚本文件、ssh 只传 "sh /path/to/this"，引号问题就消失了，而且脚本
#   可以单独测试、单独版本化。
#
# 输出：一段 JSON（stdout），字段与 glances 的 quicklook/fs/sensors 同名，
# 让 naspanel.uc 的解析保持稳定。读不到的字段输出 null，**不编造数字**。
#
# 用法（由路由器的 naspanel.uc 调用；也可手动跑）：
#   sh /usr/local/bin/fnos-collector.sh
#
# 前提（见 docs/框架-面板即代码.md §3.6）：面板机 → 路由器 → 本机 两跳
# 都是 ssh 密钥免密（BatchMode=yes），不交互问密码。

set -u

# ---- 工具函数 ---------------------------------------------------------

jstr() {   # 字符串转 JSON 字符串：转义反斜杠、双引号、控制字符
    printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr -d '\n\r\t'
}

# CPU 占用：两次采样 /proc/stat 的差分（间隔 0.4s），和 glances 的口径一致。
# 第一次采样拿不到差分，所以先睡一下——0.4s 对 5-10 秒轮询可接受。
# 所有 /proc 读取都 2>/dev/null：读不到就输出 null，**不往 stderr 吐错**
# （stderr 会混进 ssh 的输出流，把 JSON 弄脏）。
cpu_pct() {
    a=$(awk '/^cpu /{print $2+$3+$4+$5+$6+$7+$8, $5+$6}' /proc/stat 2>/dev/null) || return 0
    sleep 0.4
    b=$(awk '/^cpu /{print $2+$3+$4+$5+$6+$7+$8, $5+$6}' /proc/stat 2>/dev/null) || return 0
    [ -z "$a" ] || [ -z "$b" ] && return 0
    awk -v a1="${a% *}" -v a2="${a#* }" -v b1="${b% *}" -v b2="${b#* }" \
        'BEGIN{ t=(b1-a1); if (t<=0){print "null"; exit}
               printf "%.1f\n", 100.0*(1.0-(b2-a2)/t) }' 2>/dev/null
}

mem_pct() {   # 已用占比（不含可回收缓存），与 glances "mem" 口径接近
    awk '/^MemTotal/{t=$2} /^MemAvailable/{a=$2} END{ if(!t||t<=0){print "null";exit}
        printf "%.1f\n", 100.0*(t-a)/t }' /proc/meminfo 2>/dev/null
}

swap_pct() {
    awk '/^SwapTotal/{t=$2} /^SwapFree/{f=$2} END{ if(!t||t<=0){print "null";exit}
        printf "%.1f\n", 100.0*(t-f)/t }' /proc/meminfo 2>/dev/null
}

load1() { awk '{print $1}' /proc/loadavg 2>/dev/null; }
uptime_s() { awk '{print int($1)}' /proc/uptime 2>/dev/null; }
# 核数：不能数 /proc/stat 里的 ^processor 行——fnOS 的 6.18 内核已经没有这些
# 行了（真机实测 grep/awk 都得 0，而 nproc 得 4）。用 nproc，退到 getconf。
nproc() {
    # 不能写成 `[ -z $n ] && n=$(getconf) || n='' `：n 非空时 && 短路、|| 触发，
    # 反而把 n 清空（本地踩过）。分步写。
    n=$(nproc 2>/dev/null) || n=''
    if [ -z "$n" ]; then
        n=$(getconf _NPROCESSORS_ONLN 2>/dev/null) || n=''
    fi
    case "$n" in ''|*[!0-9]*) n=0 ;; esac
    echo "$n"
}

# ---- 1. quicklook -----------------------------------------------------
CPU=$(cpu_pct); MEM=$(mem_pct); SWAP=$(swap_pct)
LOAD=$(load1); UP=$(uptime_s); CORES=$(nproc)
HOST=$(jstr "$(cat /etc/hostname 2>/dev/null || echo -n '')")
DISTRO=$(jstr "$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-}")")
KVER=$(jstr "$(uname -r 2>/dev/null || echo -n '')")
# UP 当前不进 JSON（下游不读 uptime），保留变量供将来用；_ 前缀避免 lint 报未用
_UP=$UP

# ---- 2. fs：只报 >=1G 的本地真实挂载，忽略伪文件系统和网络存储
# 不能用 `df | while ... done` 收集：管道里的 while 跑在子 shell，printf 会
# 直接写到 stdout 而不是 FS 变量，整段 fs 就漏到 JSON 前面去了（本地试跑
# 抓出来的）。改成先把 df 存进变量，再用 here-doc 逐行读。
#
# 挂载点必须取**最后一列**（$NF）：文件系统名可以带空格（飞牛的云盘挂载叫
# "1000-xxx:cloud-storage/v1/dav"，真机实测），按固定列号取会把 Used/Size 读错位
# （实测 used 读成空、size 读成 1024-blocks×1000）。df -P 的列固定为：
#   Filesystem 1024-blocks Used Available Capacity Mounted-on
# 所以从右往左数最稳：$NF=挂载点，$(NF-4)=总块数，$(NF-3)=已用。
# 跳过 NFS/云盘挂载：同一个网络卷会被挂好几次（真机 5 个 /vol02/*），
# 当成本地盘上报会让面板满屏重复项。只报设备上真实的盘。
FS="["
first=1
# 多带一列"文件系统名"用于过滤：飞牛的 NFS 类型叫 mount.trim_nfs（df -x nfs
# 匹配不到，真机实测），云盘是 WebDAV（容量是假的 1PB）。同一块盘会被挂好几次
# （/fs、/vol1、overlay 各一份），按 (size,used) 去重只报一次。
_DF=$(df -P -k -x nfs -x nfs4 -x cifs -x smbfs 2>/dev/null \
        | awk 'NR>1 {print $(NF-4)"\t"$(NF-3)"\t"$NF"\t"$1}')
_SEEN=':'
while IFS="$(printf '\t')" read -r _size _used _mnt _fsname; do
    case "$_mnt" in *://*|/proc|/sys|/dev|/dev/shm|/run|/run/*) continue ;; esac
    case "$_fsname" in *trim_nfs*|*nfs*|*:cloud-storage*|overlay|*dav*) continue ;; esac
    _k="$_size:$_used"
    case "$_SEEN" in *":$_k:"*) continue ;; esac
    _SEEN="$_SEEN$_k:"
    case "$_size" in ''|*[!0-9]*) continue ;; esac
    case "$_used" in ''|*[!0-9]*) continue ;; esac
    [ -z "$_mnt" ] && continue
    [ "$_size" -lt 1048576 ] && continue          # <1G（单位 KB）
    mnt=$(printf '%s' "$_mnt" | sed 's|^/rootfs||')
    [ $first -eq 0 ] && FS="$FS,"
    first=0
    pct=$(awk -v u="$_used" -v s="$_size" 'BEGIN{ if(s<=0){print "null";exit} printf "%.1f", 100.0*u/s }')
    # df -k 的单位是 1KiB 块 → 字节要 ×1024，不是 ×1000（glances 口径是字节）
    FS="$FS{\"mnt_point\":\"$(jstr "$mnt")\",\"size\":$((_size * 1024)),\"used\":$((_used * 1024)),\"percent\":$pct}"
done <<EOF
$_DF
EOF
FS="$FS]"

# ---- 3. sensors：温度。没有 hwmon 就输出 []，不编造
# 注意：这里**不能用 printf 往 stdout 写**——那会把 JSON 漏到 quicklook 前面去
# （本地和真机都抓到过）。所有段都是先攒进变量，最后一起输出。
SENSORS="["
first=1
for hw in /sys/class/hwmon/hwmon*/temp1_input; do
    [ -r "$hw" ] || continue
    v=$(cat "$hw" 2>/dev/null) || continue
    case "$v" in ''|*[!0-9]*) continue ;; esac
    lbl=$(cat "${hw%_input}_label" 2>/dev/null || echo -n 'temp')
    [ $first -eq 0 ] && SENSORS="$SENSORS,"
    first=0
    SENSORS="$SENSORS{\"label\":\"$(jstr "$lbl")\",\"value\":$((v / 1000))}"
done
SENSORS="$SENSORS]"

# ---- 4. mdstat：每个 md 设备一行 {name,state,active,devices}
# 设备计数看行尾的 [UU] 标记：U=正常，(_)=故障/缺失。比解析设备名稳。
MD="["
first=1
_MD=$(awk '/^md[0-9]/ { line=$0; name=$1; sub(":","",name)
    st=$3; n=0; ok=0
    for(i=4;i<=NF;i++){ if($i ~ /^\[/){ s=$i; gsub(/[\[\]]/,"",s)
        n=length(s); ok=gsub(/U/,"",s); break } }
    printf "%s %s %d %d\n", name, st, ok, n }' /proc/mdstat 2>/dev/null)
while read -r name st act tot; do
    [ -z "$name" ] && continue
    [ $first -eq 0 ] && MD="$MD,"
    first=0
    MD="$MD{\"name\":\"$(jstr "$name")\",\"state\":\"$(jstr "$st")\",\"active\":$act,\"devices\":$tot}"
done <<EOF
$_MD
EOF
MD="$MD]"

# ---- 输出（与 naspanel.uc 的分段约定一致）-----------------------------
# 每段用 ===X=== 分隔，和原来从 glances 拼出来的格式一一对应，下游解析不动。
printf '{"cpu":%s,"mem":%s,"load":%s,"swap":%s,"cpu_log_core":%s,"hostname":"%s","os_name":"Linux","linux_distro":"%s","kernel_version":"%s"}\n' \
    "${CPU:-null}" "${MEM:-null}" "${LOAD:-null}" "${SWAP:-null}" "${CORES:-0}" "$HOST" "$DISTRO" "$KVER"
echo "===A==="
printf '%s\n' "$FS"
echo "===B==="
printf '%s\n' "$SENSORS"
echo "===C==="
cat /proc/mdstat 2>/dev/null | head -4
echo "===END==="
