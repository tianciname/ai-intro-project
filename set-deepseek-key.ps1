param([switch]$Dialog)

$ErrorActionPreference = 'Stop'
if ($Dialog) {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $prompt = [System.Windows.Forms.Form]::new()
    $prompt.Text = '听讼 · DeepSeek API Key'
    $prompt.StartPosition = 'CenterScreen'
    $prompt.TopMost = $true
    $prompt.ClientSize = [System.Drawing.Size]::new(460, 154)
    $prompt.FormBorderStyle = 'FixedDialog'
    $prompt.MaximizeBox = $false
    $prompt.MinimizeBox = $false
    $label = [System.Windows.Forms.Label]::new()
    $label.Text = '请粘贴 DeepSeek API Key。输入内容会隐藏。'
    $label.SetBounds(16, 17, 425, 25)
    $box = [System.Windows.Forms.TextBox]::new()
    $box.UseSystemPasswordChar = $true
    $box.SetBounds(16, 48, 425, 28)
    $status = [System.Windows.Forms.Label]::new()
    $status.SetBounds(16, 82, 425, 22)
    $save = [System.Windows.Forms.Button]::new()
    $save.Text = '保存'
    $save.SetBounds(262, 112, 82, 28)
    $cancel = [System.Windows.Forms.Button]::new()
    $cancel.Text = '取消'
    $cancel.SetBounds(359, 112, 82, 28)
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $prompt.Controls.AddRange(@($label, $box, $status, $save, $cancel))
    $prompt.AcceptButton = $save
    $prompt.CancelButton = $cancel
    $prompt.Add_Shown({ $prompt.Activate(); [void]$box.Focus() })
    $destination = Join-Path $PSScriptRoot '.deepseek-key'
    $save.Add_Click({
        $candidate = $box.Text.Trim()
        if ($candidate -notmatch '^sk-[!-~]+$') {
            $status.Text = '密钥应以 sk- 开头。'
            return
        }
        try {
            [System.IO.File]::WriteAllText($destination, $candidate, [System.Text.UTF8Encoding]::new($false))
            $box.Clear()
            $prompt.DialogResult = [System.Windows.Forms.DialogResult]::OK
        } catch {
            $status.Text = '无法保存。请检查项目目录的权限。'
        } finally {
            $candidate = $null
        }
    })
    try { [void]$prompt.ShowDialog() } finally { $box.Clear(); $prompt.Dispose() }
    return
}

$secret = Read-Host 'Enter your DeepSeek API key (input is hidden)' -AsSecureString
try {
    $key = [System.Net.NetworkCredential]::new('', $secret).Password.Trim()
    if ($key -notmatch '^sk-[!-~]+$') {
        throw 'Expected a DeepSeek API key starting with sk-. The existing key was kept.'
    }
    $path = Join-Path $PSScriptRoot '.deepseek-key'
    [System.IO.File]::WriteAllText($path, $key, [System.Text.UTF8Encoding]::new($false))
    Write-Host 'Saved for this workspace. Reload the app to use DeepSeek.'
} finally {
    $key = $null
    $secret.Dispose()
}
