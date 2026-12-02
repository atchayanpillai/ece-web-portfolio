<?php
declare(strict_types=1);

header('Content-Type: application/json; charset=UTF-8');

if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') {
    http_response_code(204);
    exit;
}

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    http_response_code(405);
    echo json_encode(['error' => 'Method not allowed']);
    exit;
}

/**
 * Load key=value pairs from a local .env file when environment variables are not injected by the host.
 */
function loadEnvFile(string $path): array
{
    $vars = [];
    if (!is_file($path) || !is_readable($path)) {
        return $vars;
    }

    $lines = file($path, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
    if ($lines === false) {
        return $vars;
    }

    foreach ($lines as $line) {
        $trimmed = trim($line);
        if ($trimmed === '' || str_starts_with($trimmed, '#')) {
            continue;
        }
        $pos = strpos($trimmed, '=');
        if ($pos === false) {
            continue;
        }
        $key = trim(substr($trimmed, 0, $pos));
        $val = trim(substr($trimmed, $pos + 1));
        $val = trim($val, "\"'");
        if ($key !== '') {
            $vars[$key] = $val;
        }
    }

    return $vars;
}

function getConfig(string $key, array $fileEnv, string $default = ''): string
{
    $val = getenv($key);
    if ($val !== false && trim($val) !== '') {
        return trim($val);
    }
    if (isset($_ENV[$key]) && trim((string)$_ENV[$key]) !== '') {
        return trim((string)$_ENV[$key]);
    }
    if (isset($fileEnv[$key]) && trim($fileEnv[$key]) !== '') {
        return trim($fileEnv[$key]);
    }
    return $default;
}

/**
 * Read a complete single or multi-line SMTP server response.
 */
function smtpRead($socket): array
{
    $response = '';
    $code = 0;

    while (($line = fgets($socket, 2048)) !== false) {
        $response .= $line;
        if (strlen($line) >= 4 && $line[3] === ' ') {
            $code = (int)substr($line, 0, 3);
            break;
        }
        if (strlen($line) < 4) {
            break;
        }
    }

    return [$code, trim($response)];
}

/**
 * Send an SMTP command and assert an expected 3-digit status code.
 */
function smtpCommand($socket, string $command, array $expectedCodes, string $step): void
{
    fwrite($socket, $command . "\r\n");
    [$code, $resp] = smtpRead($socket);
    if (!in_array($code, $expectedCodes, true)) {
        throw new RuntimeException("SMTP {$step} failed ({$code}): {$resp}");
    }
}

/**
 * Send a multipart (plain + HTML) enquiry email using direct SMTP over SSL or STARTTLS.
 */
function sendSmtpEmail(
    string $host,
    int $port,
    string $sender,
    string $appPassword,
    string $receiver,
    string $visitorName,
    string $visitorContact,
    string $visitorMessage
): void {
    $transport = ($port === 465) ? "ssl://{$host}:{$port}" : "tcp://{$host}:{$port}";
    $context = stream_context_create([
        'ssl' => [
            'verify_peer' => true,
            'verify_peer_name' => true,
            'allow_self_signed' => false,
        ],
    ]);

    $socket = @stream_socket_client($transport, $errno, $errstr, 15, STREAM_CLIENT_CONNECT, $context);
    if (!$socket) {
        throw new RuntimeException("Could not connect to SMTP server ({$errno}): {$errstr}");
    }

    stream_set_timeout($socket, 15);

    try {
        [$greetCode, $greetResp] = smtpRead($socket);
        if ($greetCode !== 220) {
            throw new RuntimeException("SMTP greeting failed ({$greetCode}): {$greetResp}");
        }

        $ehloHost = preg_replace('/[^a-zA-Z0-9.-]/', '', (string)($_SERVER['SERVER_NAME'] ?? 'localhost'));
        if ($ehloHost === '') {
            $ehloHost = 'localhost';
        }

        smtpCommand($socket, "EHLO {$ehloHost}", [250], 'EHLO');

        if ($port !== 465) {
            smtpCommand($socket, 'STARTTLS', [220], 'STARTTLS');
            if (!stream_socket_enable_crypto($socket, true, STREAM_CRYPTO_METHOD_TLS_CLIENT)) {
                throw new RuntimeException('Failed to establish TLS encryption');
            }
            smtpCommand($socket, "EHLO {$ehloHost}", [250], 'EHLO after STARTTLS');
        }

        smtpCommand($socket, 'AUTH LOGIN', [334], 'AUTH LOGIN');
        smtpCommand($socket, base64_encode($sender), [334], 'AUTH username');
        smtpCommand($socket, base64_encode($appPassword), [235], 'AUTH password');

        smtpCommand($socket, "MAIL FROM:<{$sender}>", [250], 'MAIL FROM');
        smtpCommand($socket, "RCPT TO:<{$receiver}>", [250, 251], 'RCPT TO');
        smtpCommand($socket, 'DATA', [354], 'DATA');

        $safeSubjectName = trim(str_replace(["\r", "\n"], ' ', substr($visitorName, 0, 60)));
        $encodedSubject = '=?UTF-8?B?' . base64_encode("New Portfolio Enquiry from {$safeSubjectName}") . '?=';
        $boundary = '=_PortBnd_' . bin2hex(random_bytes(12));
        $domain = substr(strrchr($sender, '@') ?: '@localhost', 1);
        $messageId = sprintf('<%s.%s@%s>', time(), bin2hex(random_bytes(6)), $domain);

        $headers = [
            'Date: ' . date('r'),
            "Message-ID: {$messageId}",
            "From: Portfolio Enquiry <{$sender}>",
            "To: <{$receiver}>",
            "Subject: {$encodedSubject}",
            'MIME-Version: 1.0',
            "Content-Type: multipart/alternative; boundary=\"{$boundary}\"",
        ];

        if (filter_var($visitorContact, FILTER_VALIDATE_EMAIL) !== false) {
            $safeReply = str_replace(["\r", "\n"], '', $visitorContact);
            $headers[] = "Reply-To: {$safeReply}";
        }

        $plainBody = "You received a new enquiry from your portfolio website.\n\n"
            . "Name: {$visitorName}\n"
            . "Contact: {$visitorContact}\n\n"
            . "Message:\n{$visitorMessage}\n";

        $escapedName = htmlspecialchars($visitorName, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
        $escapedContact = htmlspecialchars($visitorContact, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
        $escapedMessage = nl2br(htmlspecialchars($visitorMessage, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8'));

        $htmlBody = <<<HTML
<!DOCTYPE html>
<html>
  <body style="font-family: Arial, sans-serif; background:#f8fafc; padding:20px; color:#0f172a;">
    <div style="max-width:560px; margin:auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:10px; padding:24px;">
      <h2 style="margin-top:0; color:#0284c7;">New Portfolio Enquiry</h2>
      <p><strong>Name:</strong> {$escapedName}</p>
      <p><strong>Contact:</strong> {$escapedContact}</p>
      <p><strong>Message:</strong></p>
      <div style="background:#f1f5f9; padding:14px; border-radius:8px; line-height:1.5;">
        {$escapedMessage}
      </div>
    </div>
  </body>
</html>
HTML;

        $mimePayload = implode("\r\n", $headers) . "\r\n\r\n"
            . "--{$boundary}\r\n"
            . "Content-Type: text/plain; charset=UTF-8\r\n"
            . "Content-Transfer-Encoding: base64\r\n\r\n"
            . chunk_split(base64_encode($plainBody), 76, "\r\n")
            . "--{$boundary}\r\n"
            . "Content-Type: text/html; charset=UTF-8\r\n"
            . "Content-Transfer-Encoding: base64\r\n\r\n"
            . chunk_split(base64_encode($htmlBody), 76, "\r\n")
            . "--{$boundary}--\r\n";

        // Dot-stuffing per RFC 5321 before terminating DATA with <CRLF>.<CRLF>
        $mimePayload = preg_replace('/^\./m', '..', $mimePayload);
        fwrite($socket, $mimePayload . "\r\n.\r\n");

        [$dataCode, $dataResp] = smtpRead($socket);
        if ($dataCode !== 250) {
            throw new RuntimeException("SMTP message send failed ({$dataCode}): {$dataResp}");
        }

        fwrite($socket, "QUIT\r\n");
        smtpRead($socket);
    } finally {
        fclose($socket);
    }
}

$rawInput = file_get_contents('php://input');
$data = json_decode($rawInput !== false ? $rawInput : '', true);

if (!is_array($data)) {
    http_response_code(400);
    echo json_encode(['error' => 'No data received']);
    exit;
}

$name = trim((string)($data['name'] ?? ''));
$contact = trim((string)($data['contact'] ?? ''));
$enquiry = trim((string)($data['enquiry'] ?? ''));

if ($name === '' || $contact === '' || $enquiry === '') {
    http_response_code(400);
    echo json_encode(['error' => 'All fields are required']);
    exit;
}

if (strlen($name) > 100 || strlen($contact) > 100 || strlen($enquiry) > 1000) {
    http_response_code(400);
    echo json_encode(['error' => 'Text is too long']);
    exit;
}

$fileEnv = loadEnvFile(dirname(__DIR__) . '/pass.env');
$sender = getConfig('MAIL_SENDER', $fileEnv);
$receiver = getConfig('MAIL_RECEIVER', $fileEnv, $sender);
$appPassword = str_replace(' ', '', getConfig('MAIL_APP_PASSWORD', $fileEnv));
$smtpHost = getConfig('SMTP_HOST', $fileEnv, 'smtp.gmail.com');
$smtpPort = (int)getConfig('SMTP_PORT', $fileEnv, '465');

if ($sender === '' || $receiver === '' || $appPassword === '' || $appPassword === 'your-16-char-app-password') {
    http_response_code(500);
    echo json_encode(['error' => 'Mail service is not configured on the server.']);
    exit;
}

try {
    sendSmtpEmail($smtpHost, $smtpPort, $sender, $appPassword, $receiver, $name, $contact, $enquiry);
    http_response_code(200);
    echo json_encode([
        'status' => 'success',
        'message' => 'Enquiry sent successfully!',
        'email_sent' => true,
    ]);
} catch (Throwable $e) {
    error_log('Portfolio enquiry email error: ' . $e->getMessage());
    http_response_code(500);
    echo json_encode(['error' => 'Unable to send email right now. Please try again later.']);
}
