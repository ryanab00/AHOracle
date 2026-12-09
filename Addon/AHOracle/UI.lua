-- UI.lua : the AHOracle window.
--
--   Scan      scan the AH you're at, see how fresh each faction's data is
--   Settings  toggles and data info
--
-- Everything else (prices, history, recipes and crafting) lives on the
-- website; recipes are still recorded in the background (Recipes.lua) and
-- tooltip prices still show (Prices.lua).
--
-- Stock Blizzard templates throughout so it looks like part of the game.

local A = _G.AHOracle

local W, H = 620, 480
local FACTIONS = { "Alliance", "Horde", "Neutral" }

local frame
local panels, tabButtons = {}, {}
local current = "scan"


local function Label(parent, template, text)
    local fs = parent:CreateFontString(nil, "OVERLAY", template or "GameFontHighlight")
    fs:SetJustifyH("LEFT")
    if text then fs:SetText(text) end
    return fs
end

local function Button(parent, text, w, h, onClick)
    local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
    b:SetSize(w, h or 22)
    b:SetText(text)
    b:SetScript("OnClick", onClick)
    return b
end

local function Check(parent, text, get, set)
    local c = CreateFrame("CheckButton", nil, parent, "InterfaceOptionsCheckButtonTemplate")
    c.Text:SetText(text)
    c:SetScript("OnClick", function(self) set(self:GetChecked() and true or false) end)
    c.Sync = function(self) self:SetChecked(get()) end
    return c
end

local function AtAuctionHouse()
    return A.atAuctionHouse and true or false
end

-- -------------------------------------------------------------------------
-- Scan tab
-- -------------------------------------------------------------------------
local function BuildScan(p)
    p.where = Label(p, "GameFontNormal");          p.where:SetPoint("TOPLEFT", 8, -4)
    p.status = Label(p, "GameFontHighlightLarge"); p.status:SetPoint("TOPLEFT", 8, -28); p.status:SetWidth(W - 60)
    p.detail = Label(p, "GameFontHighlightSmall"); p.detail:SetPoint("TOPLEFT", 8, -52); p.detail:SetWidth(W - 60)

    local bar = CreateFrame("StatusBar", nil, p)
    bar:SetSize(W - 52, 20); bar:SetPoint("TOPLEFT", 8, -72)
    bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
    bar:SetStatusBarColor(0.2, 0.6, 1.0)
    bar:SetMinMaxValues(0, 100)
    local bg = bar:CreateTexture(nil, "BACKGROUND"); bg:SetAllPoints(); bg:SetColorTexture(0, 0, 0, 0.5)
    bar.text = Label(bar, "GameFontHighlightSmall"); bar.text:SetPoint("CENTER")
    p.bar = bar

    p.scanBtn = Button(p, "Scan", 140, 26, function() A:StartScan() end)
    p.scanBtn:SetPoint("TOPLEFT", 8, -102)
    p.catBtn = Button(p, "Scan by category", 140, 26, function() A:StartFullScan() end)
    p.catBtn:SetPoint("LEFT", p.scanBtn, "RIGHT", 8, 0)
    p.cancelBtn = Button(p, "Cancel", 90, 26, function() A:CancelScan() end)
    p.cancelBtn:SetPoint("LEFT", p.catBtn, "RIGHT", 8, 0)
    p.fast = Label(p, "GameFontHighlightSmall"); p.fast:SetPoint("TOPLEFT", 10, -136); p.fast:SetWidth(W - 60)

    local head = Label(p, "GameFontNormal", "This realm's data"); head:SetPoint("TOPLEFT", 8, -166)
    local cols = { { "Faction", 90 }, { "Your last scan", 150 }, { "Price data (everyone)", 170 }, { "Seen while browsing", 140 } }
    p.grid = {}
    local x = 10
    for c, col in ipairs(cols) do
        local h = Label(p, "GameFontNormalSmall", col[1]); h:SetPoint("TOPLEFT", x, -188)
        p.grid[c] = {}
        for r = 1, 3 do
            local fs = Label(p, "GameFontHighlightSmall"); fs:SetPoint("TOPLEFT", x, -188 - r * 18)
            p.grid[c][r] = fs
        end
        x = x + col[2]
    end

    p.hint = Label(p, "GameFontDisableSmall",
        "Scans and recorded recipes are saved when you log out or /reload; the AHOracle watcher uploads them.\n"
        .. "The fast scan reads the whole AH in one query (allowed about every 15 minutes).")
    p.hint:SetPoint("BOTTOMLEFT", 8, 6); p.hint:SetWidth(W - 60)
end

local function UpdateScan(p)
    local faction = A:DetectFaction()
    local atAH = AtAuctionHouse()
    p.where:SetText(string.format("%s-%s  |cff888888|r  %s", A:RegionCode(), A:RealmName(),
        atAH and faction and ("|cffffffff" .. faction .. " auction house|r") or "|cff888888not at an auction house|r"))

    local scanning = A.state == A.STATE.SCANNING
    if scanning then
        p.status:SetText(string.format("Scanning... %d%%", A.progress or 0))
        p.detail:SetText(tostring(A.scanDetail or ""))
    elseif A.state == A.STATE.COMPLETE and A.lastStats then
        p.status:SetText("|cff55ff55Scan complete|r")
        p.detail:SetText(string.format("%d listings from the %s AH in %ds.",
            A.lastStats.listings, A.lastStats.faction, A.lastStats.seconds))
    elseif not atAH then
        p.status:SetText("Open an auction house to scan")
        p.detail:SetText("")
    else
        local hrs = A:HoursSince(A:LastScanTime(faction))
        if not hrs then
            p.status:SetText("|cffffcc55Nobody has scanned this AH yet|r")
            p.detail:SetText("A scan starts this realm's price history.")
        elseif hrs >= (A.db.settings.staleHours or 24) then
            p.status:SetText(string.format("|cffffcc55Data is %s old|r", A.FormatAge(A:LastScanTime(faction)):gsub(" ago", "")))
            p.detail:SetText("A fresh scan updates prices for everyone.")
        else
            p.status:SetText("Ready")
            p.detail:SetText("Last full scan " .. A.FormatAge(A:LastScanTime(faction)) .. ".")
        end
    end
    p.bar:SetValue(A.progress or 0)
    p.bar.text:SetText(string.format("%d%%", A.progress or 0))

    local fast = false
    if atAH then
        local ok, res = pcall(A.CanFastScan, A)
        fast = ok and res
    end
    if scanning then p.scanBtn:Disable(); p.catBtn:Disable(); p.cancelBtn:Enable()
    elseif atAH and faction then p.scanBtn:Enable(); p.catBtn:Enable(); p.cancelBtn:Disable()
    else p.scanBtn:Disable(); p.catBtn:Disable(); p.cancelBtn:Disable() end
    p.fast:SetText(not atAH and "" or fast and "|cff55ff55Fast scan ready.|r Scan reads the whole AH at once."
        or "|cffffcc55Fast scan is on cooldown.|r Scan will go category by category (slower) until it's ready.")

    for r, f in ipairs(FACTIONS) do
        local own = A:GetScan(f)
        local server = A:FactionData(f)
        local frag = A:GetFragments(f)
        p.grid[1][r]:SetText(f)
        p.grid[2][r]:SetText(own and string.format("%s, %d listings", A.FormatAge(own.scan_timestamp), #own.listings) or "|cff666666never|r")
        p.grid[3][r]:SetText(server and server.last_scan and server.last_scan > 0 and A.FormatAge(server.last_scan) or "|cff666666none|r")
        p.grid[4][r]:SetText(#frag.listings > 0 and string.format("%d prices", #frag.listings) or "|cff666666-|r")
    end
end

-- -------------------------------------------------------------------------
-- Settings tab
-- -------------------------------------------------------------------------
StaticPopupDialogs["AHORACLE_CLEAR"] = {
    text = "Delete this account's saved AHOracle scans and browsing data?\n(Recorded recipes are kept.)",
    button1 = YES or "Yes", button2 = NO or "No",
    OnAccept = function()
        A.db.scans, A.db.fragments = {}, {}
        A.db.diagnostics.lastFullScanAt, A.db.diagnostics.lastFragmentAt = 0, 0
        A:Print("Scan data cleared.")
        A:UpdateUI()
    end,
    timeout = 0, whileDead = true, hideOnEscape = true, preferredIndex = 3,
}

local function BuildSettings(p)
    local s = function(k) return function() return A.db.settings[k] end end
    local set = function(k) return function(v) A.db.settings[k] = v end end
    p.checks = {
        Check(p, "Record prices while browsing the AH (between full scans)", s("passiveScan"), set("passiveScan")),
        Check(p, "Show AHOracle prices in item tooltips", s("showTooltip"), set("showTooltip")),
        Check(p, "Open this window when the auction house opens", s("autoOpen"), set("autoOpen")),
        Check(p, "Show minimap button", function() return not A.db.settings.hideMinimapButton end,
            function(v) A.db.settings.hideMinimapButton = not v; A:UpdateMinimapButton() end),
    }
    for i, c in ipairs(p.checks) do c:SetPoint("TOPLEFT", 4, -4 - (i - 1) * 26) end

    local head = Label(p, "GameFontNormal", "About this data"); head:SetPoint("TOPLEFT", 8, -122)
    p.info = Label(p, "GameFontHighlightSmall"); p.info:SetPoint("TOPLEFT", 10, -142); p.info:SetWidth(W - 60)
    p.info:SetSpacing(3)

    p.clear = Button(p, "Clear scan data...", 150, 22, function() StaticPopup_Show("AHORACLE_CLEAR") end)
    p.clear:SetPoint("BOTTOMLEFT", 8, 8)
end

local function UpdateSettings(p)
    for _, c in ipairs(p.checks) do c:Sync() end
    local interface, season, hardcore = A:ClientInfo()
    local data = _G.AHOracleData
    local realm = A:RealmData()
    local connected = A:ConnectedRealms()
    local lines = {
        string.format("AHOracle %s  |cff888888|r  client interface %d%s%s", A.version, interface,
            season and season > 0 and (", season " .. season) or "", hardcore and ", hardcore" or ""),
        string.format("Realm: %s-%s%s", A:RegionCode(), A:RealmName(),
            #connected > 1 and ("  (connected: " .. table.concat(connected, ", ") .. ")") or ""),
        realm and string.format("Price data file: generated %s", A.FormatAge(data.generated_at))
            or "Price data file: |cffffcc55none for this realm|r (run the AHOracle watcher)",
        string.format("Recipes recorded for this game version: %d", (function()
            local n = 0; for _ in pairs(A:RecipeBucket().list) do n = n + 1 end; return n end)()),
        "Slash commands: /aho, /aho scan [categories], /aho price <item>, /aho tooltip",
    }
    p.info:SetText(table.concat(lines, "\n"))
end

-- -------------------------------------------------------------------------
-- Window
-- -------------------------------------------------------------------------
local TABS = {
    { key = "scan", label = "Scan", build = BuildScan, update = UpdateScan },
    { key = "settings", label = "Settings", build = BuildSettings, update = UpdateSettings },
}

local function SelectTab(key)
    current = key
    for _, t in ipairs(TABS) do
        local on = t.key == key
        panels[t.key]:SetShown(on)
        local b = tabButtons[t.key]
        if on then b:LockHighlight(); b:GetFontString():SetTextColor(1, 1, 1)
        else b:UnlockHighlight(); b:GetFontString():SetTextColor(1, 0.82, 0) end
        if on and panels[t.key].Load then panels[t.key]:Load() end
    end
    A:UpdateUI()
end

function A:CreateUI()
    if frame then return frame end
    local ok, f = pcall(CreateFrame, "Frame", "AHOracleFrame", UIParent, "BasicFrameTemplateWithInset")
    if not ok then
        f = CreateFrame("Frame", "AHOracleFrame", UIParent, "BackdropTemplate")
        f:SetBackdrop({ bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background-Dark",
            edgeFile = "Interface\\DialogFrame\\UI-DialogBox-Border", tile = true, tileSize = 32, edgeSize = 32,
            insets = { left = 8, right = 8, top = 8, bottom = 8 } })
        local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
        close:SetPoint("TOPRIGHT", -4, -4)
    end
    f:SetSize(W, H)
    f:SetPoint("CENTER")
    f:SetFrameStrata("HIGH")
    f:SetMovable(true); f:EnableMouse(true); f:SetClampedToScreen(true)
    f:RegisterForDrag("LeftButton")
    f:SetScript("OnDragStart", f.StartMoving)
    f:SetScript("OnDragStop", f.StopMovingOrSizing)
    f:Hide()
    tinsert(UISpecialFrames, "AHOracleFrame")   -- Escape closes it

    local title = f.TitleText or f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    if not f.TitleText then title:SetPoint("TOP", 0, -14) end
    title:SetText("AHOracle")

    local x = 12
    for _, t in ipairs(TABS) do
        local b = Button(f, t.label, 96, 22, function() SelectTab(t.key) end)
        b:SetPoint("TOPLEFT", x, -30)
        tabButtons[t.key] = b
        x = x + 100

        local p = CreateFrame("Frame", nil, f)
        p:SetPoint("TOPLEFT", 14, -60)
        p:SetPoint("BOTTOMRIGHT", -14, 10)
        t.build(p)
        p:Hide()
        panels[t.key] = p
    end

    -- Live parts (fast-scan cooldown, data age) refresh once a second while open.
    local elapsed = 0
    f:SetScript("OnUpdate", function(_, dt)
        elapsed = elapsed + dt
        if elapsed >= 1 then elapsed = 0; A:UpdateUI() end
    end)

    frame = f
    SelectTab("scan")
    return f
end

function A:ShowFrame(tabKey)
    local f = self:CreateUI()
    f:Show()
    SelectTab(tabKey or current)
end

function A:ToggleFrame()
    local f = self:CreateUI()
    if f:IsShown() then f:Hide() else self:ShowFrame() end
end

-- Called often (every scan page); only the live parts are redrawn here.
function A:UpdateUI()
    if not frame or not frame:IsShown() or not self.db then return end
    for _, t in ipairs(TABS) do
        if t.key == current and t.update then t.update(panels[t.key]) end
    end
end
