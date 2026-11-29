-- Recipes.lua : record the recipes of any profession window you open.
--
-- New game versions (WoW Forever) add and change recipes over time, and no
-- static database keeps up. Every time a player opens a profession window we
-- read the recipes it shows and save them; the watcher uploads them with the
-- scans, and the website uses them for crafting costs.
--
-- AHOracleDB.recipes["<interface>|<season>"] = {
--     interface, season, hardcore, updated_at,
--     list = { ["<profession>:<recipe name>"] = {
--         name, profession, spell_id, output_item_id, made_min, made_max,
--         reagents = { {item_id, count}, ... }, seen_at }, ... } }
--
-- Classic has two windows: TradeSkill (most professions) and Craft
-- (Enchanting, Beast Training). Both are read the same way.

local A = _G.AHOracle

local function ItemID(link)
    return link and tonumber(link:match("item:(%d+)"))
end

local function SpellID(link)
    return link and tonumber(link:match("enchant:(%d+)") or link:match("spell:(%d+)"))
end

-- One API table per window kind, so the reader below is shared.
local KINDS = {
    trade = {
        line      = function() return GetTradeSkillLine and GetTradeSkillLine() end,
        count     = function() return GetNumTradeSkills and GetNumTradeSkills() or 0 end,
        info      = function(i) local name, kind = GetTradeSkillInfo(i); return name, kind end,
        itemLink  = function(i) return GetTradeSkillItemLink and GetTradeSkillItemLink(i) end,
        spellLink = function(i) return GetTradeSkillRecipeLink and GetTradeSkillRecipeLink(i) end,
        made      = function(i) if GetTradeSkillNumMade then return GetTradeSkillNumMade(i) end end,
        nReagents = function(i) return GetTradeSkillNumReagents(i) or 0 end,
        reagent   = function(i, j) local _, _, count = GetTradeSkillReagentInfo(i, j); return count end,
        reagentLink = function(i, j) return GetTradeSkillReagentItemLink(i, j) end,
    },
    craft = {
        line      = function() return GetCraftDisplaySkillLine and GetCraftDisplaySkillLine() end,
        count     = function() return GetNumCrafts and GetNumCrafts() or 0 end,
        info      = function(i) local name, _, kind = GetCraftInfo(i); return name, kind end,
        itemLink  = function(i) return GetCraftItemLink and GetCraftItemLink(i) end,
        spellLink = function(i) return GetCraftRecipeLink and GetCraftRecipeLink(i) end,
        made      = function() return 1, 1 end,
        nReagents = function(i) return GetCraftNumReagents(i) or 0 end,
        reagent   = function(i, j) local _, _, count = GetCraftReagentInfo(i, j); return count end,
        reagentLink = function(i, j) return GetCraftReagentItemLink(i, j) end,
    },
}

function A:RecipeBucket()
    local interface, season, hardcore = self:ClientInfo()
    local key = tostring(interface) .. "|" .. tostring(season)
    self.db.recipes = self.db.recipes or {}
    local b = self.db.recipes[key]
    if not b then
        b = { interface = interface, season = season, hardcore = hardcore, list = {} }
        self.db.recipes[key] = b
    end
    return b
end

-- Reads every recipe in the open window. Returns (recipes read, new ones) or nil.
function A:CaptureRecipes(kindName)
    if not self.db then return end
    local api = KINDS[kindName]
    local profession = api.line()
    if not profession or profession == "" or profession == "UNKNOWN" then return end
    local bucket = self:RecipeBucket()
    local now, read, added = time(), 0, 0

    for i = 1, api.count() do
        local ok, name, kind = pcall(api.info, i)
        if ok and name and kind ~= "header" and kind ~= "subheader" then
            local okL, link = pcall(api.itemLink, i)
            local output = okL and ItemID(link) or nil
            local okS, slink = pcall(api.spellLink, i)
            local spell = (okS and SpellID(slink)) or (okL and SpellID(link)) or nil
            local reagents, complete = {}, true
            for j = 1, api.nReagents(i) do
                local id = ItemID(api.reagentLink(i, j))
                local count = api.reagent(i, j)
                if id and count then
                    reagents[#reagents + 1] = { id, count }
                else
                    complete = false   -- item info not loaded yet; next update fills it
                end
            end
            if complete and #reagents > 0 then
                local lo, hi = api.made(i)
                local key = profession .. ":" .. name
                if not bucket.list[key] then added = added + 1 end
                bucket.list[key] = {
                    name = name, profession = profession, spell_id = spell,
                    output_item_id = output, made_min = lo or 1, made_max = hi or lo or 1,
                    reagents = reagents, seen_at = now,
                }
                read = read + 1
            end
        end
    end
    if read > 0 then bucket.updated_at = now end
    return read, added
end

-- Professions fire their UPDATE event many times while the window fills in
-- (and on every filter change), so coalesce into one read per burst.
local pending = {}
local function Schedule(kindName)
    if pending[kindName] then return end
    pending[kindName] = true
    C_Timer.After(0.5, function()
        pending[kindName] = nil
        local ok, read, added = pcall(A.CaptureRecipes, A, kindName)
        if ok and added and added > 0 then
            A:Print(string.format("Recorded %d new recipe%s.", added, added == 1 and "" or "s"))
        end
    end)
end

local events = CreateFrame("Frame")
for _, e in ipairs({ "TRADE_SKILL_SHOW", "TRADE_SKILL_UPDATE", "CRAFT_SHOW", "CRAFT_UPDATE" }) do
    pcall(events.RegisterEvent, events, e)
end
events:SetScript("OnEvent", function(_, event)
    Schedule(event:find("^CRAFT") and "craft" or "trade")
end)

function A:RecipeCount()
    local n = 0
    for _, b in pairs(self.db and self.db.recipes or {}) do
        for _ in pairs(b.list or {}) do n = n + 1 end
    end
    return n
end
