// Uses only the native ports shared by both generations of the UEM FIFOs.
`timescale 1ns/1ps
module fifo_case #(parameter ID = 0, WIDTH = 64, DEPTH = 1024) (output reg done);
    localparam RATIO = WIDTH / 32;
    reg rst = 0, wr_clk = 0, rd_clk = 0, wr_en = 0, rd_en = 0;
    reg [WIDTH-1:0] din = 0;
    wire [31:0] dout;
    wire full, empty, valid;

    always #2 wr_clk = ~wr_clk;
    initial begin
        #1.25;
        forever #4.25 rd_clk = ~rd_clk;
    end

    // Deliberately omit the optional rst_busy outputs. The UEM component
    // declarations and the release-independent oracle use full/empty/valid.
    generate
        if (ID == 0) begin
            fifo_generator_0 dut (.rst(rst), .wr_clk(wr_clk), .rd_clk(rd_clk), .din(din),
                .wr_en(wr_en), .rd_en(rd_en), .dout(dout), .full(full), .empty(empty), .valid(valid));
        end else if (ID == 1) begin
            peakhigh_fifo dut (.rst(rst), .wr_clk(wr_clk), .rd_clk(rd_clk), .din(din),
                .wr_en(wr_en), .rd_en(rd_en), .dout(dout), .full(full), .empty(empty), .valid(valid));
        end else begin
            sumarea_fifo dut (.rst(rst), .wr_clk(wr_clk), .rd_clk(rd_clk), .din(din),
                .wr_en(wr_en), .rd_en(rd_en), .dout(dout), .full(full), .empty(empty), .valid(valid));
        end
    endgenerate

    integer trace_fd, checked = 0;
    integer capacity = 0, i, overlap_reads = 0;
    integer cold_ready_cycles, restart_ready_cycles;
    function automatic [31:0] pattern(input integer index);
        pattern = 32'h9e3779b9 * index + 32'h1234567d;
    endfunction

    task automatic reset_fifo(output integer ready_cycles);
        begin
            @(negedge wr_clk);
            rst = 1;
            repeat (32) @(posedge rd_clk);
            #1;
            if (empty !== 1 || full !== 1)
                $fatal(1, "FIFO %0d reset flags empty=%b full=%b", ID, empty, full);
            @(negedge wr_clk);
            rst = 0;
            ready_cycles = 0;
            while (full !== 0 && ready_cycles < 100) begin
                @(negedge wr_clk);
                ready_cycles = ready_cycles + 1;
            end
            if (full !== 0 || empty !== 1)
                $fatal(1, "FIFO %0d failed to recover from reset", ID);
        end
    endtask

    task automatic put(input integer first_word);
        begin
            @(negedge wr_clk);
            if (full !== 0) $fatal(1, "FIFO %0d unexpected full at %0d", ID, first_word);
            if (WIDTH == 64) din = {pattern(first_word), pattern(first_word+1)};
            else din = pattern(first_word);
            wr_en = 1;
            @(posedge wr_clk);
            #1 wr_en = 0;
        end
    endtask

    task automatic get_word(input integer index);
        begin
            @(negedge rd_clk);
            while (empty === 1) @(negedge rd_clk);
            if (empty !== 0) $fatal(1, "FIFO %0d unknown empty", ID);
            rd_en = 1;
            @(posedge rd_clk);
            #1;
            if (valid !== 1 || dout !== pattern(index))
                $fatal(1, "FIFO %0d word %0d expected %08h got %08h valid=%b",
                    ID, index, pattern(index), dout, valid);
            $fdisplay(trace_fd, "%08h", dout);
            checked = checked + 1;
            rd_en = 0;
        end
    endtask

    task automatic check_empty;
        begin
            repeat (8) @(negedge rd_clk);
            if (empty !== 1 || valid !== 0) $fatal(1, "FIFO %0d failed to go empty", ID);
            rd_en = 1;
            repeat (3) begin
                @(posedge rd_clk);
                #1;
                if (valid !== 0 || empty !== 1) $fatal(1, "FIFO %0d accepted an empty read", ID);
            end
            rd_en = 0;
        end
    endtask

    initial begin
        done = 0;
        trace_fd = $fopen($sformatf("fifo-%0d.hex", ID), "w");
        if (trace_fd == 0) $fatal(1, "cannot open FIFO trace");
        #200;
        reset_fifo(cold_ready_cycles);
        // Reset a partly occupied FIFO. Stale words must never reappear.
        for (i = 0; i < 13; i = i+1) put(900000+i*RATIO);
        repeat (12) @(negedge rd_clk);
        if (empty !== 0) $fatal(1, "FIFO %0d never advertised the pre-reset data", ID);
        reset_fifo(restart_ready_cycles);
        check_empty;

        // Observe the first full indication, push a sentinel while full,
        // and drain every accepted word in order. Report the precise depth.
        while (full === 0 && capacity <= DEPTH) begin
            put(capacity*RATIO);
            capacity = capacity + 1;
        end
        if (full !== 1 || capacity < DEPTH-1 || capacity > DEPTH)
            $fatal(1, "FIFO %0d full boundary at %0d writes", ID, capacity);
        @(negedge wr_clk);
        din = {WIDTH{1'b1}};
        wr_en = 1;
        repeat (3) @(posedge wr_clk);
        #1 wr_en = 0;
        for (i = 0; i < capacity*RATIO; i = i+1) get_word(i);
        check_empty;

        // New data after the full drain forces address wrap and exercises
        // simultaneous asynchronous reads/writes, including valid bubbles.
        fork
            begin : producer
                integer j;
                for (j = 0; j < 129; j = j+1) begin
                    if (j % 7 == 0) repeat (3) @(negedge wr_clk);
                    put(500000+j*RATIO);
                end
            end
            begin : consumer
                integer j;
                for (j = 0; j < 129*RATIO; j = j+1) begin
                    if (j % 11 == 0) begin
                        repeat (2) @(negedge rd_clk);
                        if (valid !== 0) $fatal(1, "FIFO %0d valid during read gap", ID);
                    end
                    get_word(500000+j);
                    overlap_reads = overlap_reads + 1;
                end
            end
        join
        check_empty;
        $fclose(trace_fd);
        $display("FIFO_RESULT id=%0d capacity=%0d words=%0d wrap_words=%0d cold_ready=%0d restart_ready=%0d",
            ID, capacity, checked, overlap_reads, cold_ready_cycles, restart_ready_cycles);
        done = 1;
    end
endmodule

module fifo_tb;
    wire raw_done, peak_done, area_done;
    fifo_case #(0, 64, 1024) raw_fifo(raw_done);
    fifo_case #(1, 64, 16384) peak_fifo(peak_done);
    fifo_case #(2, 32, 65536) area_fifo(area_done);
    initial begin
        wait (raw_done && peak_done && area_done);
        $display("FIFO_SUITE_PASS");
        $finish;
    end
    initial begin
        #2000000;
        $fatal(1, "FIFO simulation timed out");
    end
endmodule
