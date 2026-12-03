-- tb_sd_pmod.vhdl -- the MEGA65's two SD buses on the K325T: bus 0 = sd_emu (the Rockchip's card
-- image), bus 1 = k325t_sd_pmod + a real card in the J12 Pmod (SPI SD card model below).
--
--   SdCardCtrl -> bus switch (a copy of iomapper's, $D680 <- $C0/$C1) -> bus 0: sd_emu
--                                                                      -> bus 1: k325t_sd_pmod -> card
-- Checks:
--   * bus 1: init (CMD0, CMD8, ACMD41 answered "idle" BUSY41 times first), reads (CMD17), single
--     (CMD24) and multi-block (CMD25 + FC/FD tokens) writes into the card's memory, read back;
--   * bus 0: init + read + write through sd_emu while bus 1 is not selected;
--   * isolation: the card sees NO SCLK edge while bus 0 is in use, sd_emu sees none while bus 1
--     is in use (and nothing is written to the other card);
--   * hide (bridge ctrl bit 6): the card sees no edge and CS stays high, the controller finds
--     no card on bus 1 (busy after a reset, as HYPPO's probe expects);
--   * pad + card delays (generics, ps): TOUT = FPGA register -> card pin (SCLK/MOSI/CS),
--     TODLY = card output delay after SCLK falls, TIN = card pin -> FPGA MISO.
--     Default 6 + 14 + 6 ns (14 ns = SD default-speed tODLY max).  A total near one SCLK period
--     (49.4 ns at 20.25 MHz) must FAIL: run with TODLY_PS=45000 as the failing control.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity tb_sd_pmod is
  generic ( TOUT_PS : integer := 6000; TODLY_PS : integer := 14000; TIN_PS : integer := 6000;
            BUSY41 : integer := 5;
            -- control: the OLD arrangement (J12 card in parallel with sd_emu on one bus) must fail
            -- the isolation checks
            OLD_PARALLEL : boolean := false );
end entity;

architecture sim of tb_sd_pmod is
  constant TCLK : time := 24.69 ns;          -- 40.5 MHz cpuclock
  constant TOUT : time := TOUT_PS * 1 ps;
  constant TODLY : time := TODLY_PS * 1 ps;
  constant TIN : time := TIN_PS * 1 ps;

  signal clk : std_logic := '0';
  signal done : boolean := false;

  -- host side of SdCardCtrl
  signal reset_i, rd_i, wr_i : std_logic := '0';
  signal wmulti, wfirst, wlast : std_logic := '0';
  signal addr_i  : std_logic_vector(31 downto 0) := (others => '0');
  signal data_i, data_o : std_logic_vector(7 downto 0) := (others => '0');
  signal busy_o, hs_o : std_logic;
  signal hs_i : std_logic := '0';
  signal err_o : std_logic_vector(15 downto 0);
  signal cs_sd, sclk_sd, mosi_sd, miso_sd : std_logic;

  -- bus switch ($D680 bit 7)
  signal sel : std_logic := '0';
  signal cs_bo, sclk_o, mosi_o, miso_i : std_logic;        -- bus 0
  signal cs2_bo, sclk2_o, mosi2_o, miso2_i : std_logic;    -- bus 1
  signal hide : std_logic := '0';

  -- J12 pads and the card's pins
  signal pad_cs, pad_sclk, pad_mosi, pad_miso : std_logic;
  signal card_cs, card_sclk, card_mosi : std_logic;
  signal card_miso : std_logic := '1';
  signal present : std_logic;
  signal diag : std_logic_vector(95 downto 0);

  -- sd_emu + a model server
  signal rd_req, wr_req, rd_ready, wr_ack, inited, rd_error : std_logic := '0';
  signal lba : unsigned(31 downto 0);
  signal seq, ccnt, lcmd : unsigned(7 downto 0);
  signal rba, wba : unsigned(8 downto 0);
  signal rbd, wbd : std_logic_vector(7 downto 0);
  signal wbwe : std_logic;
  type buf_t is array (0 to 511) of std_logic_vector(7 downto 0);
  signal rbuf, wbuf : buf_t;
  signal emu_served, emu_written : integer := 0;

  -- edge counters (SCLK rising edges while that card's CS is low)
  signal card_edges, emu_edges : integer := 0;
  signal card_writes : integer := 0;

  function pat(l : integer; i : integer) return std_logic_vector is
  begin
    return std_logic_vector(to_unsigned((l * 7 + i * 13 + i / 256) mod 256, 8));
  end function;
  function wpat(l : integer; i : integer) return std_logic_vector is
  begin
    return std_logic_vector(to_unsigned((l * 3 + i * 5 + 1) mod 256, 8));
  end function;
begin
  clk <= not clk after TCLK/2 when not done;

  ctl : entity work.SdCardCtrl
    port map (sdhc_i => '1', clk_i => clk, reset_i => reset_i, rd_i => rd_i, wr_i => wr_i,
              write_multi => wmulti, write_multi_first => wfirst, write_multi_last => wlast,
              addr_i => addr_i, data_i => data_i, data_o => data_o, busy_o => busy_o,
              hndShk_i => hs_i, hndShk_o => hs_o, error_o => err_o,
              cs_bo => cs_sd, sclk_o => sclk_sd, mosi_o => mosi_sd, miso_i => miso_sd);

  -- iomapper.vhdl's switch (sd_bitbash = '0'): CS shared, the other bus' SCLK / MOSI held '1'
  cs_bo  <= cs_sd;
  cs2_bo <= cs_sd;
  sclk_o  <= sclk_sd when sel = '0' else '1';
  mosi_o  <= mosi_sd when sel = '0' else '1';
  sclk2_o <= sclk_sd when sel = '1' or OLD_PARALLEL else '1';
  mosi2_o <= mosi_sd when sel = '1' or OLD_PARALLEL else '1';
  miso_sd <= miso_i when sel = '0' else miso2_i;

  -- bus 0: the card image
  emu : entity work.sd_emu
    port map (clk => clk, sd_cs_n => cs_bo, sd_sclk => sclk_o, sd_mosi => mosi_o, sd_miso => miso_i,
              rd_req => rd_req, wr_req => wr_req, req_lba => lba, req_seq => seq,
              rd_ready => rd_ready, rd_error => rd_error, wr_ack => wr_ack, rbuf_addr => rba, rbuf_data => rbd,
              wbuf_we => wbwe, wbuf_addr => wba, wbuf_data => wbd, inited => inited,
              cmd_count => ccnt, last_cmd => lcmd);

  process (clk) begin
    if rising_edge(clk) then
      rbd <= rbuf(to_integer(rba));
      if wbwe = '1' then wbuf(to_integer(wba)) <= wbd; end if;
    end if;
  end process;

  server : process
  begin
    wait until rd_req = '1' or wr_req = '1' or done;
    if done then wait; end if;
    if rd_req = '1' then
      for i in 0 to 511 loop rbuf(i) <= pat(to_integer(lba), i); end loop;
      wait for 2 us;
      rd_ready <= '1';
      wait until rd_req = '0';
      rd_ready <= '0';
      emu_served <= emu_served + 1;
    else
      wait for 1 us;
      for i in 0 to 511 loop
        assert wbuf(i) = wpat(to_integer(lba), i) report "EMU WRITE DATA MISMATCH" severity failure;
      end loop;
      emu_written <= emu_written + 1;
      wait until rising_edge(clk); wr_ack <= '1';
      wait until rising_edge(clk); wr_ack <= '0';
      wait until wr_req = '0';
    end if;
  end process;

  process (sclk_o) begin
    if rising_edge(sclk_o) and cs_bo = '0' then emu_edges <= emu_edges + 1; end if;
  end process;

  -- bus 1: the Pmod glue, pad delays, the card
  pmod : entity work.k325t_sd_pmod
    port map (clk => clk, diag => diag, hide => hide, cs2_bo => cs2_bo, sclk2_o => sclk2_o, mosi2_o => mosi2_o, miso2_i => miso2_i,
              pad_cs => pad_cs, pad_sclk => pad_sclk, pad_mosi => pad_mosi, pad_miso => pad_miso,
              pad_cd_n => '0', card_present => present);
  card_cs   <= transport pad_cs after TOUT;
  card_sclk <= transport pad_sclk after TOUT;
  card_mosi <= transport pad_mosi after TOUT;
  pad_miso  <= transport card_miso after TIN;

  -- SPI-mode SDHC card model: bit-level command / token detection (the MEGA65 controller sends
  -- odd numbers of clocks between operations), responses byte-aligned after the frame end,
  -- MISO changes TODLY after SCLK falls.  1024 sectors of memory.
  card : process
    type mem_t is array (0 to 1023, 0 to 511) of std_logic_vector(7 downto 0);
    variable mem : mem_t;
    type q_t is array (0 to 1023) of std_logic_vector(7 downto 0);
    variable q : q_t;
    variable qh, qt : integer := 0;                -- queue head / tail
    variable txb : std_logic_vector(7 downto 0) := x"FF";
    variable txn : integer := 0;                   -- bits of txb still to send
    type st_t is (S_OFF, S_IDLE_CMD, S_CMD, S_TOKEN, S_DATA);
    variable st : st_t := S_OFF;
    variable spi_mode, ready, app : boolean := false;
    variable n41 : integer := 0;
    variable cmd : std_logic_vector(47 downto 0);
    variable nb : integer;
    variable win : std_logic_vector(7 downto 0);
    variable multi : boolean := false;
    variable wlba, di : integer;
    variable dbyte : std_logic_vector(7 downto 0);
    variable idx : integer;
    variable arg : unsigned(31 downto 0);
    procedure push(b : std_logic_vector(7 downto 0)) is
    begin
      q(qt) := b; qt := (qt + 1) mod 1024;
    end procedure;
  begin
    for s in 0 to 1023 loop for i in 0 to 511 loop mem(s, i) := pat(s + 50000, i); end loop; end loop;
    loop
      wait until card_sclk'event or done;
      exit when done;
      if card_cs = '1' then
        card_miso <= transport '1' after TODLY;      -- released (the Pmod's pull-up)
        txn := 0; qh := qt;
        if st /= S_OFF then st := S_IDLE_CMD; end if;
      elsif rising_edge(card_sclk) then
        card_edges <= card_edges + 1;
        case st is
          when S_OFF | S_IDLE_CMD =>
            if card_mosi = '0' then st := S_CMD; cmd := (others => '1'); cmd(0) := '0'; nb := 1; end if;
          when S_CMD =>
            cmd := cmd(46 downto 0) & card_mosi; nb := nb + 1;
            if nb = 48 then
              -- a command frame: 0 1 index(6) arg(32) crc(7) 1
              idx := to_integer(unsigned(cmd(45 downto 40)));
              arg := unsigned(cmd(39 downto 8));
              st := S_IDLE_CMD;
              push(x"FF");                                   -- Ncr = 1 byte
              if idx = 0 then
                spi_mode := true; ready := false; n41 := 0; push(x"01");
              elsif not spi_mode then
                qh := qt;                                    -- not in SPI mode: no answer
              elsif app and idx = 41 then
                n41 := n41 + 1;
                if n41 > BUSY41 then ready := true; end if;
                if ready then push(x"00"); else push(x"01"); end if;
              elsif idx = 55 then
                if ready then push(x"00"); else push(x"01"); end if;
              elsif idx = 8 then
                push(x"01"); push(x"00"); push(x"00"); push(x"01"); push(x"AA");
              elsif not ready then
                push(x"05");                                 -- idle + illegal command
              elsif idx = 17 then
                wlba := to_integer(arg);
                push(x"00"); push(x"FF"); push(x"FF"); push(x"FE");
                for i in 0 to 511 loop push(mem(wlba mod 1024, i)); end loop;
                push(x"12"); push(x"34");
              elsif idx = 24 or idx = 25 then
                wlba := to_integer(arg); multi := idx = 25;
                push(x"00"); st := S_TOKEN; win := x"FF";
              else
                push(x"00");
              end if;
              app := idx = 55;
            end if;
          when S_TOKEN =>
            win := win(6 downto 0) & card_mosi;
            if (win = x"FE" and not multi) or (win = x"FC" and multi) then
              st := S_DATA; nb := 0; di := 0;
            elsif win = x"FD" and multi then
              push(x"FF"); for k in 1 to 6 loop push(x"00"); end loop;   -- stop: busy, then idle
              st := S_IDLE_CMD;
            end if;
          when S_DATA =>
            dbyte := dbyte(6 downto 0) & card_mosi; nb := nb + 1;
            if nb = 8 then
              nb := 0;
              if di < 512 then mem(wlba mod 1024, di) := dbyte; end if;
              di := di + 1;
              if di = 514 then                               -- 512 data + 2 CRC
                card_writes <= card_writes + 1;
                push(x"E5");                                 -- data accepted
                for k in 1 to 20 loop push(x"00"); end loop; -- busy while programming
                if multi then wlba := wlba + 1; st := S_TOKEN; win := x"FF"; else st := S_IDLE_CMD; end if;
              end if;
            end if;
        end case;
      elsif falling_edge(card_sclk) then
        if txn = 0 and qh /= qt then txb := q(qh); qh := (qh + 1) mod 1024; txn := 8; end if;
        if txn > 0 then
          card_miso <= transport txb(txn - 1) after TODLY; txn := txn - 1;
        else
          card_miso <= transport '1' after TODLY;
        end if;
      end if;
    end loop;
    wait;
  end process;

  host : process
    variable got : std_logic_vector(7 downto 0);
    variable e0, c0 : integer;
    procedure wait_ready is
    begin
      wait until rising_edge(clk) and busy_o = '0';
    end procedure;
    procedure sd_reset is
    begin
      reset_i <= '1'; wait for 200 ns; reset_i <= '0'; wait for 1 us;
    end procedure;
    procedure read_block(a : integer; oncard : boolean; written : boolean := false) is
      variable exp : std_logic_vector(7 downto 0);
    begin
      addr_i <= std_logic_vector(to_unsigned(a, 32));
      wait until rising_edge(clk);
      rd_i <= '1';
      wait until rising_edge(clk) and busy_o = '1';
      rd_i <= '0';
      for i in 0 to 511 loop
        wait until rising_edge(clk) and hs_o = '1';
        got := data_o;
        if written then exp := wpat(a, i);
        elsif oncard then exp := pat(a + 50000, i);
        else exp := pat(a, i); end if;
        assert got = exp report "READ MISMATCH lba " & integer'image(a) & " byte " &
          integer'image(i) & " got " & integer'image(to_integer(unsigned(got))) severity failure;
        hs_i <= '1';
        wait until rising_edge(clk) and hs_o = '0';
        hs_i <= '0';
      end loop;
      wait_ready;
      assert err_o = x"0000" report "read error" severity failure;
      report "read OK lba " & integer'image(a);
    end procedure;
    procedure write_block(a : integer; m, f, last : std_logic) is
    begin
      addr_i <= std_logic_vector(to_unsigned(a, 32));
      wmulti <= m; wfirst <= f; wlast <= last;
      wait until rising_edge(clk);
      wr_i <= '1';
      wait until rising_edge(clk) and busy_o = '1';
      wr_i <= '0';
      for i in 0 to 511 loop
        wait until rising_edge(clk) and hs_o = '1';
        data_i <= wpat(a, i);
        hs_i <= '1';
        wait until rising_edge(clk) and hs_o = '0';
        hs_i <= '0';
      end loop;
      wait_ready;
      assert err_o = x"0000" report "write error" severity failure;
      report "write done lba " & integer'image(a);
    end procedure;
  begin
    report "delays: TOUT " & integer'image(TOUT_PS) & " ps, TODLY " & integer'image(TODLY_PS) &
           " ps, TIN " & integer'image(TIN_PS) & " ps, ACMD41 busy x" & integer'image(BUSY41);
    -- 1. bus 1 (as HYPPO: $C1 first): the Pmod card
    sel <= '1'; wait for 100 ns;
    e0 := emu_edges;
    sd_reset; wait_ready;
    assert err_o = x"0000" report "bus 1 init error" severity failure;
    report "bus 1: card init OK";
    -- the bus-1 logic analyser saw the init: SCLK edges, MISO-low bits, and the last response
    -- frozen at the last low bit (R1 = 00 of the last ACMD41: miso_at ends in 8 zero bits)
    report "analyser: edges " & integer'image(to_integer(unsigned(diag(95 downto 80)))) &
      ", MISO-low " & integer'image(to_integer(unsigned(diag(79 downto 64)))) &
      ", miso_at " & to_hstring(diag(63 downto 32)) & ", mosi_at " & to_hstring(diag(31 downto 0));
    assert unsigned(diag(95 downto 80)) > 400 and unsigned(diag(79 downto 64)) > 20
      report "analyser counts implausible" severity failure;
    assert diag(39 downto 32) = x"00" report "analyser: last response not R1 = 00" severity failure;
    read_block(2, true);                     -- HYPPO's misaligned SDHC probe sector
    read_block(0, true);
    write_block(77, '0', '0', '0');
    write_block(100, '1', '1', '0');         -- CMD25: first, middle, last + stop token
    write_block(101, '1', '0', '0');
    write_block(102, '1', '0', '1');
    read_block(77, true, true);
    read_block(100, true, true);
    read_block(101, true, true);
    read_block(102, true, true);
    read_block(5, true);
    assert card_writes = 4 report "card write count " & integer'image(card_writes) severity failure;
    assert emu_edges = e0 report "ISOLATION FAIL: sd_emu saw SCLK edges while bus 1 was used" severity failure;
    assert emu_served = 0 and emu_written = 0 report "ISOLATION FAIL: sd_emu got requests" severity failure;
    report "bus 1 OK, sd_emu saw 0 SCLK edges";

    -- 2. bus 0 ($C0): the card image; the Pmod card must see nothing
    sel <= '0'; wait for 100 ns;
    c0 := card_edges;
    sd_reset; wait_ready;
    assert err_o = x"0000" report "bus 0 init error" severity failure;
    read_block(0, false);
    read_block(12345, false);
    write_block(300, '0', '0', '0');
    assert emu_served = 2 and emu_written = 1 report "sd_emu count mismatch" severity failure;
    assert card_edges = c0 report "ISOLATION FAIL: the card saw " & integer'image(card_edges - c0) &
      " SCLK edges while bus 0 was used" severity failure;
    assert card_writes = 4 report "ISOLATION FAIL: card written via bus 0" severity failure;
    report "bus 0 OK, the Pmod card saw 0 SCLK edges";

    -- 3. hide (ctrl bit 6): bus 1 selected, but no card answers
    hide <= '1'; sel <= '1'; wait for 100 ns;
    c0 := card_edges;
    sd_reset;
    wait for 2 ms;                           -- HYPPO waits ~3 x sdwaitawhile for "not busy"
    assert busy_o = '1' report "HIDE FAIL: controller found a card on bus 1" severity failure;
    assert card_edges = c0 report "HIDE FAIL: the card saw SCLK edges" severity failure;
    assert card_cs = '1' report "HIDE FAIL: card CS low" severity failure;
    report "hide OK: no card on bus 1, 0 edges, CS high";
    -- back to bus 0 after hide (HYPPO's fallback), still works
    sel <= '0'; wait for 100 ns;
    sd_reset; wait_ready;
    read_block(9, false);
    -- 4. un-hide: the card is usable again after a reset on bus 1
    hide <= '0'; sel <= '1'; wait for 100 ns;
    sd_reset; wait_ready;
    read_block(102, true, true);
    report "TB_SD_PMOD_PASS";
    done <= true;
    wait;
  end process;

  watchdog : process
  begin
    wait for 400 ms;
    assert done report "TB_SD_PMOD TIMEOUT (controller stuck: busy " & std_logic'image(busy_o) &
      ", error " & integer'image(to_integer(unsigned(err_o))) & ")" severity failure;
    wait;
  end process;
end architecture;
