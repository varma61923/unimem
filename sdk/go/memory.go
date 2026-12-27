// Package unimem implements the same memory API for local and hosted gateways.
package unimem

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strings"
	"time"
	"unicode"
)

type Client struct {
	base, token string
	scopes      []string
	http        *http.Client
}

var awsV6Metadata = netip.MustParseAddr("fd00:ec2::254")

func isMetadataOrLinkLocal(addr netip.Addr) bool {
	if addr.Is4In6() {
		addr = addr.Unmap()
	}
	return addr.IsLinkLocalUnicast() || addr.IsLinkLocalMulticast() || addr == awsV6Metadata
}

func New(base, token, agent string, scopes []string) (*Client, error) {
	u, err := url.Parse(base)
	if err != nil {
		return nil, err
	}
	host := strings.Trim(strings.ToLower(u.Hostname()), "[]")
	loopback := host == "localhost" || host == "127.0.0.1" || host == "::1"
	if strings.IndexFunc(base, unicode.IsSpace) >= 0 || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.Host == "" || (u.Scheme != "https" && !(u.Scheme == "http" && loopback)) {
		return nil, fmt.Errorf("use HTTPS or a loopback gateway without embedded credentials")
	}
	if addr, err := netip.ParseAddr(host); err == nil && isMetadataOrLinkLocal(addr) {
		return nil, fmt.Errorf("refusing link-local or cloud-metadata address %q", host)
	}
	dialer := &net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}
	transport := &http.Transport{
		MaxIdleConns:        32,
		IdleConnTimeout:     60 * time.Second,
		TLSHandshakeTimeout: 10 * time.Second,
		ForceAttemptHTTP2:   true,
		DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
			dialHost, dialPort, err := net.SplitHostPort(address)
			if err != nil {
				return nil, err
			}
			ips, err := net.DefaultResolver.LookupNetIP(ctx, "ip", dialHost)
			if err != nil {
				return nil, err
			}
			if len(ips) == 0 {
				return nil, fmt.Errorf("gateway host %q resolved no usable addresses", dialHost)
			}
			for _, ip := range ips {
				if isMetadataOrLinkLocal(ip) {
					return nil, fmt.Errorf("refusing connection to link-local or metadata address %s", ip)
				}
			}
			var lastErr error
			for _, ip := range ips {
				if (network == "tcp4" && !ip.Is4()) || (network == "tcp6" && !ip.Is6()) {
					continue
				}
				conn, err := dialer.DialContext(ctx, network, net.JoinHostPort(ip.String(), dialPort))
				if err == nil {
					return conn, nil
				}
				lastErr = err
			}
			if lastErr != nil {
				return nil, lastErr
			}
			return nil, fmt.Errorf("gateway host %q resolved no addresses matching %s", dialHost, network)
		},
	}
	labels := make([]string, 0, len(scopes)+1)
	for _, label := range scopes {
		if agent != "" && strings.HasPrefix(label, "agent:") {
			continue
		}
		labels = append(labels, label)
	}
	if agent != "" {
		labels = append(labels, "agent:"+agent)
	}
	return &Client{strings.TrimRight(base, "/"), token, labels, &http.Client{Timeout: 30 * time.Second, Transport: transport,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}, nil
}
func (c *Client) Call(ctx context.Context, operation string, data map[string]any) (map[string]any, error) {
	switch operation {
	case "add", "batch", "search", "profile", "reflect", "outcome", "check-action", "propose", "turn", "team-read", "record-put", "record-search", "record-forget", "record-reap-due":
	default:
		return nil, fmt.Errorf("unknown memory operation")
	}
	return c.request(ctx, "memory", operation, data)
}
func (c *Client) request(ctx context.Context, category, operation string, data map[string]any) (map[string]any, error) {
	body := map[string]any{}
	for key, value := range data {
		body[key] = value
	}
	ctxLabels := make([]string, len(c.scopes))
	copy(ctxLabels, c.scopes)
	body["context"] = ctxLabels
	encoded, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	method, endpoint := "POST", c.base+"/v1/"+category+"/"+operation
	var payload io.Reader = bytes.NewReader(encoded)
	if category == "learning" && (operation == "capabilities" || operation == "status") {
		query := url.Values{}
		if experiment, ok := data["experiment_id"]; ok {
			value, valid := experiment.(string)
			if !valid {
				return nil, fmt.Errorf("experiment_id must be a string")
			}
			query.Set("experiment_id", value)
		}
		for _, label := range c.scopes {
			query.Add("context", label)
		}
		endpoint += "?" + query.Encode()
		method, payload = "GET", nil
	}
	req, err := http.NewRequestWithContext(ctx, method, endpoint, payload)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.token != "" {
		req.Header.Set("Authorization", "Bearer "+c.token)
	}
	response, err := c.http.Do(req)
	if err != nil {
		return nil, err
	}
	defer response.Body.Close()
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		errBody, _ := io.ReadAll(io.LimitReader(response.Body, 4096))
		_, _ = io.Copy(io.Discard, io.LimitReader(response.Body, 64*1024))
		snippet := strings.TrimSpace(string(errBody))
		if snippet != "" {
			return nil, fmt.Errorf("gateway HTTP %d: %s", response.StatusCode, snippet)
		}
		return nil, fmt.Errorf("gateway HTTP %d", response.StatusCode)
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, 8*1024*1024+1))
	if err != nil {
		return nil, err
	}
	if len(raw) > 8*1024*1024 {
		return nil, fmt.Errorf("memory response too large")
	}
	var result map[string]any
	err = json.Unmarshal(raw, &result)
	if err == nil && result == nil {
		return nil, fmt.Errorf("memory response must be an object")
	}
	return result, err
}
func (c *Client) Add(ctx context.Context, text string) (map[string]any, error) {
	return c.Call(ctx, "add", map[string]any{"text": text, "local": true})
}
func (c *Client) Search(ctx context.Context, query string) (map[string]any, error) {
	return c.Call(ctx, "search", map[string]any{"query": query})
}
func (c *Client) Reflect(ctx context.Context, query, occasion string, budget int) (map[string]any, error) {
	return c.Call(ctx, "reflect", map[string]any{"query": query, "occasion_id": occasion, "budget": budget})
}
func (c *Client) Profile(ctx context.Context, query string) (map[string]any, error) {
	return c.Call(ctx, "profile", map[string]any{"query": query})
}
func (c *Client) Outcome(ctx context.Context, occasion string, succeeded bool) (map[string]any, error) {
	return c.Call(ctx, "outcome", map[string]any{"occasion_id": occasion, "succeeded": succeeded})
}

// OutcomeReward reports a graded outcome in [0, 1], realized by the gateway's audited randomized rounding.
func (c *Client) OutcomeReward(ctx context.Context, occasion string, reward float64) (map[string]any, error) {
	if math.IsNaN(reward) || reward < 0 || reward > 1 {
		return nil, fmt.Errorf("reward must be a finite number between 0 and 1")
	}
	return c.Call(ctx, "outcome", map[string]any{"occasion_id": occasion, "reward": reward})
}

// OutcomeMetrics reports named measurements that the store's configured utility scores into a reward.
func (c *Client) OutcomeMetrics(ctx context.Context, occasion string, metrics map[string]float64) (map[string]any, error) {
	if len(metrics) == 0 || len(metrics) > 64 {
		return nil, fmt.Errorf("metrics must hold 1 to 64 numbers")
	}
	for name, value := range metrics {
		if math.IsNaN(value) || math.IsInf(value, 0) {
			return nil, fmt.Errorf("metric %q must be finite", name)
		}
	}
	return c.Call(ctx, "outcome", map[string]any{"occasion_id": occasion, "metrics": metrics})
}

// PutRecord stores a versioned envelope without changing its payload or lineage.
func (c *Client) PutRecord(ctx context.Context, record map[string]any) (map[string]any, error) {
	return c.Call(ctx, "record-put", map[string]any{"record": record})
}

// SearchRecords reads the ranked first page of matching memory records.
func (c *Client) SearchRecords(ctx context.Context, query string, limit int) (map[string]any, error) {
	return c.searchRecords(ctx, query, limit, false)
}

// SearchRecordsTail reads the newest matching writes first for polling and reconciliation.
func (c *Client) SearchRecordsTail(ctx context.Context, query string, limit int) (map[string]any, error) {
	return c.searchRecords(ctx, query, limit, true)
}

func (c *Client) searchRecords(ctx context.Context, query string, limit int, tail bool) (map[string]any, error) {
	body := map[string]any{"query": query, "limit": limit}
	if tail {
		body["tail"] = true
	}
	return c.Call(ctx, "record-search", body)
}

func (c *Client) ForgetRecord(ctx context.Context, id, reason string) (map[string]any, error) {
	return c.Call(ctx, "record-forget", map[string]any{"id": id, "reason": reason})
}

// TeamRead reads shared memory entries across identities in a team space.
func (c *Client) TeamRead(ctx context.Context, identities []string, teamSpace string) (map[string]any, error) {
	if teamSpace == "" {
		teamSpace = "default"
	}
	return c.Call(ctx, "team-read", map[string]any{"identities": identities, "team_space": teamSpace})
}

// ReapDueRecords erases 1..100 due roots; dependent records may also be erased.
// The hosted operation requires an admin credential.
func (c *Client) ReapDueRecords(ctx context.Context, limit int) (map[string]any, error) {
	if limit < 1 || limit > 100 {
		return nil, fmt.Errorf("expiration batch must be in 1..100")
	}
	return c.Call(ctx, "record-reap-due", map[string]any{"limit": limit})
}

// Turn captures and retrieves in one request. Options may include text, budget,
// event and payload; session, query and client scope stay pinned.
func (c *Client) Turn(ctx context.Context, session, query string, options map[string]any) (map[string]any, error) {
	body := map[string]any{}
	for key, value := range options {
		body[key] = value
	}
	body["session_id"], body["query"] = session, query
	return c.Call(ctx, "turn", body)
}
