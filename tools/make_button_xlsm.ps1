$ErrorActionPreference = 'Stop'
$root = 'D:\workbuddy\日常工作\日程表项目'
$out  = Join-Path $root '点我生成日程表.xlsm'
$vba  = Join-Path $root 'tools\vba_source.txt'
if (Test-Path $out) { Remove-Item $out -Force }

$xl = New-Object -ComObject Excel.Application
$xl.Visible = $false
$xl.DisplayAlerts = $false
$xl.ScreenUpdating = $false

try {
    $wb = $xl.Workbooks.Add()
    $ws = $wb.Worksheets.Item(1)
    $ws.Name = '控制台'

    $ws.Columns.Item(1).ColumnWidth = 24
    $ws.Columns.Item(2).ColumnWidth = 30
    $ws.Columns.Item(3).ColumnWidth = 12
    $ws.Columns.Item(4).ColumnWidth = 12

    # 标题
    $r1 = $ws.Range('A1:D1')
    $r1.Merge() | Out-Null
    $r1.Value2 = '南京分行班子成员日程表 · 生成器'
    $r1.Font.Name = '黑体'
    $r1.Font.Size = 16
    $r1.Font.Bold = $true
    $r1.Font.Color = 16777215
    $r1.Interior.Color = 6699556
    $r1.HorizontalAlignment = -4108
    $r1.VerticalAlignment = -4108
    $ws.Rows.Item(1).RowHeight = 44

    # 说明文字
    $lines = @(
        @(3,  '源数据在「南京分行班子成员日程表（…）-登记表.xlsx」里维护，本文件不存数据。'),
        @(4,  '程序自动找该目录下最新的登记表，每周新建文件也不用改设置。'),
        @(5,  '新事项可以直接加在表格最后一行，点生成后自动排到对应日期和时段。'),
        @(6,  '生成结果在 output 文件夹，每次运行前会自动备份源表。')
    )
    foreach ($l in $lines) {
        $c = $ws.Cells.Item($l[0], 1)
        $c.Value2 = $l[1]
        $c.Font.Name = '微软雅黑'
        $c.Font.Size = 9
        $c.Font.Color = 5916991
    }

    # 先存成启用宏的格式，便于写入 VBA
    $wb.SaveAs($out, 52)

    # 注入 VBA
    $code = [IO.File]::ReadAllText($vba, [Text.Encoding]::UTF8)
    $mod = $wb.VBProject.VBComponents.Add(1)
    $mod.Name = 'RiChengBiao'
    $mod.CodeModule.AddFromString($code)

    function Add-Btn($ws, $left, $top, $w, $h, $caption, $macro, $fill, $fsize) {
        $sh = $ws.Shapes.AddShape(5, $left, $top, $w, $h)
        $sh.Name = 'btn_' + $macro
        $sh.OnAction = $macro
        $sh.Fill.ForeColor.RGB = $fill
        $sh.Line.Visible = 0
        $sh.Shadow.Visible = 0
        try {
            $tf = $sh.TextFrame2.TextRange
            $tf.Text = $caption
            $tf.Font.Name = '微软雅黑'
            $tf.Font.Size = $fsize
            $tf.Font.Bold = -1
            $tf.Font.Fill.ForeColor.RGB = 16777215
            $sh.TextFrame2.VerticalAnchor = 3
            $sh.TextFrame2.HorizontalAnchor = 2
        } catch {
            $sh.TextFrame.Characters().Text = $caption
            $sh.TextFrame.Characters().Font.Size = $fsize
            $sh.TextFrame.Characters().Font.Bold = $true
            $sh.TextFrame.Characters().Font.Color = 16777215
        }
        return $sh
    }

    $null = Add-Btn $ws 34 96 230 56 '生成三份表'       'BuildAll'   6699556 13
    $null = Add-Btn $ws 34 164 230 40 '只体检，不出表'   'CheckOnly'  10058347 11
    $null = Add-Btn $ws 34 212 230 40 '打开输出目录'     'OpenOutput' 10058347 11

    # 右下角签注
    $ws.Cells.Item(14, 1).Value2 = '提示：生成时会另开一个窗口显示过程，跑完按任意键关闭。'
    $ws.Cells.Item(14, 1).Font.Name = '微软雅黑'
    $ws.Cells.Item(14, 1).Font.Size = 9
    $ws.Cells.Item(14, 1).Font.Color = 8421504

    $ws.Range('A2:D2').RowHeight = 10
    $ws.Rows.Item(7).RowHeight = 12

    $wb.Save()
    $wb.Close($false)
    Write-Output "OK: $out"
} catch {
    Write-Output ("FAIL: " + $_.Exception.Message)
    try { $wb.Close($false) } catch {}
} finally {
    $xl.ScreenUpdating = $true
    $xl.Quit()
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl)
}
